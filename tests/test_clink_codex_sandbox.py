"""
A clink role can choose the Codex sandbox (issue #52).

The shipped `codex.json` runs every role with `--dangerously-bypass-approvals-and-sandbox`. A role's `sandbox`
setting replaces that flag: `read-only`, `workspace-write` and `danger-full-access` pass `-s <mode>`, and `bypass`
passes the bypass flag. The bypass flag and `-s` never go together. Without the setting, nothing changes.
"""

import json

import pytest

from clink.agents import CLIAgentError, create_agent
from clink.registry import ClinkRegistry, RegistryLoadError
from tests.fake_clink_cli import install_fake_cli
from tools.clink import CLinkTool

BYPASS = "--dangerously-bypass-approvals-and-sandbox"
SESSION_ID = "019a0000-0000-7000-8000-0000000000aa"


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    fake = install_fake_cli(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_NEW_SESSION", SESSION_ID)
    return fake


def with_codex_role(tool: CLinkTool, monkeypatch, role_name: str, sandbox: str | None, **client_update) -> None:
    """Give one codex role a sandbox, as `"sandbox"` in the role of conf/cli_clients/codex.json does."""
    client = tool._registry.get_client("codex")
    role = client.roles[role_name].model_copy(update={"sandbox": sandbox})
    client = client.model_copy(update={"roles": {**client.roles, role_name: role}, **client_update})
    original_get_client = tool._registry.get_client
    monkeypatch.setattr(
        tool._registry, "get_client", lambda name: client if name.lower() == "codex" else original_get_client(name)
    )


def option_values(argv: list[str], flag: str) -> list[str]:
    return [argv[index + 1] for index, item in enumerate(argv) if item == flag]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
async def test_a_role_sandbox_passes_s_and_not_the_bypass_flag(fake_cli, monkeypatch, mode):
    tool = CLinkTool()
    with_codex_role(tool, monkeypatch, "codereviewer", mode)

    await tool.execute({"prompt": "review", "cli_name": "codex", "role": "codereviewer"})

    argv = fake_cli.last_run()["argv"]
    assert option_values(argv, "-s") == [mode]
    assert BYPASS not in argv
    assert "--yolo" not in argv


@pytest.mark.asyncio
async def test_bypass_passes_the_bypass_flag_once_and_no_s(fake_cli, monkeypatch):
    tool = CLinkTool()
    with_codex_role(tool, monkeypatch, "default", "bypass")

    await tool.execute({"prompt": "edit", "cli_name": "codex"})

    argv = fake_cli.last_run()["argv"]
    assert argv.count(BYPASS) == 1
    assert "-s" not in argv


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["default", "planner", "codereviewer"])
async def test_without_a_sandbox_the_argv_is_unchanged(fake_cli, role):
    await CLinkTool().execute({"prompt": "review", "cli_name": "codex", "role": role})

    assert fake_cli.last_run()["argv"] == ["exec", "--json", BYPASS, "--enable", "web_search_request"]


@pytest.mark.asyncio
async def test_the_role_sandbox_replaces_a_configured_sandbox_and_yolo(fake_cli, monkeypatch):
    tool = CLinkTool()
    with_codex_role(
        tool,
        monkeypatch,
        "codereviewer",
        "read-only",
        config_args=["--json", "--yolo", "-s", "workspace-write", "--sandbox=danger-full-access", BYPASS],
    )

    await tool.execute({"prompt": "review", "cli_name": "codex", "role": "codereviewer"})

    assert fake_cli.last_run()["argv"] == ["exec", "--json", "-s", "read-only"]


@pytest.mark.asyncio
async def test_a_resumed_session_keeps_the_sandbox_before_resume(fake_cli, monkeypatch):
    tool = CLinkTool()
    with_codex_role(tool, monkeypatch, "codereviewer", "read-only")
    result = await tool.execute({"prompt": "review", "cli_name": "codex", "role": "codereviewer"})
    thread_id = json.loads(result[0].text)["continuation_offer"]["continuation_id"]

    await tool.execute(
        {"prompt": "and now?", "cli_name": "codex", "role": "codereviewer", "continuation_id": thread_id}
    )

    argv = fake_cli.last_run()["argv"]
    assert argv[-5:] == ["-s", "read-only", "resume", SESSION_ID, "-"]
    assert BYPASS not in argv


def write_config(tmp_path, monkeypatch, config: dict) -> None:
    path = tmp_path / f"{config['name']}.json"
    path.write_text(json.dumps(config))
    monkeypatch.setenv("CLI_CLIENTS_CONFIG_PATH", str(path))


def test_registry_reads_the_role_sandbox(tmp_path, monkeypatch):
    write_config(
        tmp_path,
        monkeypatch,
        {
            "name": "codex",
            "command": "codex",
            "additional_args": ["--json", BYPASS],
            "roles": {
                "codereviewer": {"prompt_path": "systemprompts/clink/codex_codereviewer.txt", "sandbox": "read-only"}
            },
        },
    )

    client = ClinkRegistry().get_client("codex")

    assert client.get_role("codereviewer").sandbox == "read-only"
    assert client.get_role("default").sandbox is None


def test_registry_rejects_an_unknown_sandbox(tmp_path, monkeypatch):
    write_config(
        tmp_path, monkeypatch, {"name": "codex", "command": "codex", "roles": {"default": {"sandbox": "read-mostly"}}}
    )

    with pytest.raises(RegistryLoadError, match="read-mostly.*read-only, workspace-write, danger-full-access, bypass"):
        ClinkRegistry()


@pytest.mark.parametrize("cli_name", ["gemini", "claude"])
def test_registry_rejects_a_sandbox_for_a_cli_without_support(tmp_path, monkeypatch, cli_name):
    write_config(
        tmp_path, monkeypatch, {"name": cli_name, "command": cli_name, "roles": {"default": {"sandbox": "read-only"}}}
    )

    with pytest.raises(RegistryLoadError, match=f"CLI '{cli_name}' does not support a role sandbox"):
        ClinkRegistry()


@pytest.mark.asyncio
async def test_an_agent_without_support_refuses_a_role_sandbox(fake_cli):
    """The registry checks first; the agent also refuses a sandbox that it cannot apply, instead of dropping it."""
    client = ClinkRegistry().get_client("gemini")
    role = client.get_role("default").model_copy(update={"sandbox": "read-only"})

    with pytest.raises(CLIAgentError, match="or a role sandbox"):
        await create_agent(client).run(role=role, prompt="hi", files=[], images=[])
    assert fake_cli.runs() == []


def test_the_shipped_roles_keep_the_bypass_default():
    client = ClinkRegistry().get_client("codex")

    assert all(role.sandbox is None for role in client.roles.values())
    assert BYPASS in client.config_args
