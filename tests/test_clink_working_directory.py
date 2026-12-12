"""
clink runs the CLI in the caller's folder (issue #52).

`working_directory_absolute_path` sets the process folder of every clink CLI. Without it, the client config's
`working_dir` is the fallback, and without that the CLI runs in the PAL server's folder, as before. A path that is
not absolute or not a directory is rejected before the CLI runs.
"""

import json
import os
from pathlib import Path

import pytest

from server import handle_call_tool
from tests.fake_clink_cli import FAKE_REPLY, install_fake_cli
from tools.clink import CLinkTool
from tools.shared.exceptions import ToolExecutionError

CLI_NAMES = ["codex", "gemini", "claude", "agy"]


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    return install_fake_cli(tmp_path, monkeypatch)


@pytest.fixture
def project(tmp_path):
    directory = tmp_path / "project"
    directory.mkdir()
    return directory


def same_folder(left, right) -> bool:
    return os.path.realpath(left) == os.path.realpath(right)


def with_config_working_dir(tool: CLinkTool, monkeypatch, cli_name: str, working_dir: Path) -> None:
    """Give one client a config working_dir, as `working_dir` in conf/cli_clients/<cli>.json does."""
    client = tool._registry.get_client(cli_name).model_copy(update={"working_dir": working_dir})
    original_get_client = tool._registry.get_client
    monkeypatch.setattr(
        tool._registry, "get_client", lambda name: client if name.lower() == cli_name else original_get_client(name)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("cli_name", CLI_NAMES)
async def test_cli_runs_in_the_working_directory(fake_cli, project, cli_name):
    result = await CLinkTool().execute(
        {"prompt": "list the files", "cli_name": cli_name, "working_directory_absolute_path": str(project)}
    )

    assert same_folder(fake_cli.last_run()["cwd"], project)
    payload = json.loads(result[0].text)
    assert FAKE_REPLY in payload["content"]
    assert same_folder(payload["metadata"]["working_dir"], project)


@pytest.mark.asyncio
@pytest.mark.parametrize("cli_name", CLI_NAMES)
async def test_config_working_dir_is_the_fallback(fake_cli, tmp_path, monkeypatch, cli_name):
    configured = tmp_path / "configured"
    configured.mkdir()
    tool = CLinkTool()
    with_config_working_dir(tool, monkeypatch, cli_name, configured)

    await tool.execute({"prompt": "list the files", "cli_name": cli_name})

    assert same_folder(fake_cli.last_run()["cwd"], configured)


@pytest.mark.asyncio
async def test_working_directory_wins_over_the_config_working_dir(fake_cli, tmp_path, project, monkeypatch):
    configured = tmp_path / "configured"
    configured.mkdir()
    tool = CLinkTool()
    with_config_working_dir(tool, monkeypatch, "codex", configured)

    await tool.execute({"prompt": "list", "cli_name": "codex", "working_directory_absolute_path": str(project)})

    assert same_folder(fake_cli.last_run()["cwd"], project)


@pytest.mark.asyncio
async def test_without_any_working_directory_the_cli_runs_in_the_server_folder(fake_cli):
    result = await CLinkTool().execute({"prompt": "list", "cli_name": "codex"})

    assert same_folder(fake_cli.last_run()["cwd"], os.getcwd())
    assert json.loads(result[0].text)["metadata"]["working_dir"] is None


@pytest.mark.asyncio
async def test_tilde_is_expanded(fake_cli, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "repo").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))

    await CLinkTool().execute({"prompt": "list", "cli_name": "codex", "working_directory_absolute_path": "~/repo"})

    assert same_folder(fake_cli.last_run()["cwd"], home / "repo")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "make_path, message",
    [
        (lambda tmp: "relative/folder", "must be an absolute path"),
        (lambda tmp: str(tmp / "missing"), "must reference an existing directory"),
        (lambda tmp: str(tmp / "a_file.txt"), "must reference an existing directory"),
    ],
)
async def test_direct_call_rejects_a_bad_working_directory(fake_cli, tmp_path, make_path, message):
    (tmp_path / "a_file.txt").write_text("not a folder")

    with pytest.raises(ToolExecutionError) as error:
        await CLinkTool().execute(
            {"prompt": "list", "cli_name": "codex", "working_directory_absolute_path": make_path(tmp_path)}
        )

    content = json.loads(error.value.payload)["content"]
    assert "Nothing ran" in content
    assert f"- `working_directory_absolute_path`: {message}" in content
    assert fake_cli.runs() == []


@pytest.mark.asyncio
async def test_server_rejects_a_missing_working_directory(fake_cli, tmp_path):
    missing = tmp_path / "missing"

    with pytest.raises(ToolExecutionError) as error:
        await handle_call_tool(
            "clink", {"prompt": "list", "cli_name": "codex", "working_directory_absolute_path": str(missing)}
        )

    content = json.loads(error.value.payload)["content"]
    assert f"- `working_directory_absolute_path`: does not exist: '{missing}'." in content
    assert fake_cli.runs() == []


@pytest.mark.asyncio
async def test_server_passes_the_working_directory(fake_cli, project):
    await handle_call_tool(
        "clink", {"prompt": "list", "cli_name": "codex", "working_directory_absolute_path": str(project)}
    )

    assert same_folder(fake_cli.last_run()["cwd"], project)


@pytest.mark.asyncio
async def test_a_follow_up_keeps_the_folder_of_the_first_call(fake_cli, project):
    """A follow-up that leaves out the folder takes it from the thread's initial_context, as it takes `role`."""
    result = await CLinkTool().execute(
        {"prompt": "list", "cli_name": "codex", "working_directory_absolute_path": str(project)}
    )
    thread_id = json.loads(result[0].text)["continuation_offer"]["continuation_id"]

    await CLinkTool().execute({"prompt": "and now?", "cli_name": "codex", "continuation_id": thread_id})

    assert same_folder(fake_cli.last_run()["cwd"], project)


def test_schema_offers_an_optional_working_directory():
    schema = CLinkTool().get_input_schema()

    assert schema["properties"]["working_directory_absolute_path"]["type"] == "string"
    assert "working_directory_absolute_path" not in schema["required"]


@pytest.mark.asyncio
async def test_a_follow_up_on_a_chat_thread_runs_in_chats_folder(fake_cli, tmp_path, project, monkeypatch):
    """chat's working_directory_absolute_path is in the thread's initial_context, so it wins over the config's."""
    from utils.conversation_memory import add_turn, create_thread

    configured = tmp_path / "configured"
    configured.mkdir()
    tool = CLinkTool()
    with_config_working_dir(tool, monkeypatch, "codex", configured)
    thread_id = create_thread("chat", {"prompt": "first", "working_directory_absolute_path": str(project)})
    add_turn(thread_id, "user", "first", tool_name="chat")
    add_turn(thread_id, "assistant", "answer", tool_name="chat", model_name="gemini-2.5-flash")

    await tool.execute({"prompt": "go on", "cli_name": "codex", "continuation_id": thread_id})

    assert same_folder(fake_cli.last_run()["cwd"], project)
