"""
clink takes the CLI's model and reasoning effort per call (issue #52).

`cli_model` and `cli_effort` are the CLI's own settings, not PAL's model routing: server.py resolves `model` for
the tools that call a model, and on a continuation it copies the last assistant turn's model into `model`. clink
calls no model, so its inputs have names that server.py does not touch.

For Codex they become `-m <model>` and `-c model_reasoning_effort="<effort>"`. The client config lists the allowed
values (`allowed_models`, `allowed_efforts`); a value that is not listed, or a CLI that does not take the setting,
is rejected before the CLI runs.
"""

import json
from unittest.mock import patch

import pytest

from clink.agents import CLIAgentError, create_agent
from clink.registry import ClinkRegistry, RegistryLoadError
from providers.registry import ModelProviderRegistry
from server import handle_call_tool
from tests.fake_clink_cli import install_fake_cli
from tests.mock_helpers import create_mock_provider
from tools.clink import CLinkTool
from tools.shared.exceptions import ToolExecutionError
from utils.conversation_memory import add_turn, create_thread

ALLOWED_MODEL = "gpt-5.6-terra"


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    return install_fake_cli(tmp_path, monkeypatch)


def option_values(argv: list[str], flag: str) -> list[str]:
    return [argv[index + 1] for index, item in enumerate(argv) if item == flag]


def error_content(error: pytest.ExceptionInfo) -> str:
    return json.loads(error.value.payload)["content"]


def with_client(tool: CLinkTool, monkeypatch, cli_name: str, **update) -> None:
    client = tool._registry.get_client(cli_name).model_copy(update=update)
    original_get_client = tool._registry.get_client
    monkeypatch.setattr(
        tool._registry, "get_client", lambda name: client if name.lower() == cli_name else original_get_client(name)
    )


@pytest.mark.asyncio
async def test_codex_gets_the_model_and_the_effort(fake_cli):
    await CLinkTool().execute(
        {"prompt": "review", "cli_name": "codex", "cli_model": ALLOWED_MODEL, "cli_effort": "high"}
    )

    argv = fake_cli.last_run()["argv"]
    assert option_values(argv, "-m") == [ALLOWED_MODEL]
    assert option_values(argv, "-c") == ['model_reasoning_effort="high"']


@pytest.mark.asyncio
async def test_without_the_inputs_codex_gets_neither(fake_cli):
    await CLinkTool().execute({"prompt": "review", "cli_name": "codex"})

    argv = fake_cli.last_run()["argv"]
    assert "-m" not in argv
    assert not any("model_reasoning_effort" in item for item in argv)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments, message",
    [
        ({"cli_model": "gpt-4o"}, "cli_model 'gpt-4o' is not allowed for CLI 'codex'. Allowed: gpt-6.1-terra"),
        ({"cli_effort": "turbo"}, "cli_effort 'turbo' is not allowed for CLI 'codex'. Allowed: low, medium, high"),
    ],
)
async def test_a_value_not_in_the_allow_list_is_rejected_with_the_allowed_values(fake_cli, arguments, message):
    with pytest.raises(ToolExecutionError) as error:
        await CLinkTool().execute({"prompt": "review", "cli_name": "codex", **arguments})

    assert message in error_content(error)
    assert fake_cli.runs() == []


@pytest.mark.asyncio
async def test_a_client_with_an_empty_allow_list_rejects_the_input(fake_cli, monkeypatch):
    tool = CLinkTool()
    with_client(tool, monkeypatch, "codex", allowed_models=[])

    with pytest.raises(ToolExecutionError) as error:
        await tool.execute({"prompt": "review", "cli_name": "codex", "cli_model": ALLOWED_MODEL})

    assert "CLI 'codex' does not take cli_model: its client config has no allowed_models" in error_content(error)
    assert fake_cli.runs() == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cli_name, arguments, field",
    [
        ("gemini", {"cli_model": "gemini-2.5-pro"}, "cli_model"),
        ("gemini", {"cli_effort": "high"}, "cli_effort"),
        ("claude", {"cli_model": "opus"}, "cli_model"),
        ("claude", {"cli_effort": "high"}, "cli_effort"),
    ],
)
async def test_a_cli_without_support_rejects_the_input(fake_cli, cli_name, arguments, field):
    with pytest.raises(ToolExecutionError) as error:
        await CLinkTool().execute({"prompt": "review", "cli_name": cli_name, **arguments})

    assert f"CLI '{cli_name}' does not take {field}" in error_content(error)
    assert fake_cli.runs() == []


@pytest.mark.asyncio
async def test_the_call_model_replaces_a_configured_model(fake_cli, monkeypatch):
    tool = CLinkTool()
    client = tool._registry.get_client("codex")
    with_client(tool, monkeypatch, "codex", config_args=[*client.config_args, "-m", "gpt-5.6-luna", "--model=x"])

    await tool.execute({"prompt": "review", "cli_name": "codex", "cli_model": ALLOWED_MODEL})

    argv = fake_cli.last_run()["argv"]
    assert option_values(argv, "-m") == [ALLOWED_MODEL]
    assert "--model=x" not in argv


@pytest.mark.asyncio
async def test_the_call_effort_replaces_a_configured_effort_and_keeps_other_overrides(fake_cli, monkeypatch):
    tool = CLinkTool()
    client = tool._registry.get_client("codex")
    with_client(
        tool, monkeypatch, "codex", config_args=[*client.config_args, "-c", "model_reasoning_effort=low", "-c", "x=1"]
    )

    await tool.execute({"prompt": "review", "cli_name": "codex", "cli_effort": "max"})

    assert option_values(fake_cli.last_run()["argv"], "-c") == ["x=1", 'model_reasoning_effort="max"']


@pytest.mark.asyncio
async def test_server_passes_the_inputs(fake_cli):
    await handle_call_tool(
        "clink", {"prompt": "review", "cli_name": "codex", "cli_model": ALLOWED_MODEL, "cli_effort": "low"}
    )

    argv = fake_cli.last_run()["argv"]
    assert option_values(argv, "-m") == [ALLOWED_MODEL]
    assert option_values(argv, "-c") == ['model_reasoning_effort="low"']


@pytest.mark.asyncio
async def test_pal_model_routing_does_not_reach_the_cli(fake_cli):
    """A chat thread continued with clink: server.py copies chat's model into `model`, and the CLI must not get it."""
    thread_id = create_thread("chat", {"prompt": "first"})
    add_turn(thread_id, "user", "first", tool_name="chat")
    add_turn(thread_id, "assistant", "answer", tool_name="chat", model_name="gemini-2.5-flash", model_provider="google")

    provider = create_mock_provider()
    with patch.object(ModelProviderRegistry, "get_provider_for_model", return_value=provider):
        await handle_call_tool("clink", {"prompt": "go on", "cli_name": "codex", "continuation_id": thread_id})

    assert "-m" not in fake_cli.last_run()["argv"]


def test_schema_offers_the_inputs_with_the_allowed_values():
    properties = CLinkTool().get_input_schema()["properties"]

    assert properties["cli_model"]["type"] == "string"
    assert properties["cli_effort"]["type"] == "string"
    assert "codex: gpt-6.1-terra" in properties["cli_model"]["description"]
    assert "codex: low, medium, high, xhigh, max" in properties["cli_effort"]["description"]
    assert "not a PAL model" in properties["cli_model"]["description"]


def test_shipped_codex_config_lists_models_and_efforts():
    client = ClinkRegistry().get_client("codex")

    assert ALLOWED_MODEL in client.allowed_models
    assert client.allowed_efforts == ["low", "medium", "high", "xhigh", "max"]


@pytest.mark.parametrize("field", ["allowed_models", "allowed_efforts"])
def test_registry_rejects_an_allow_list_for_a_cli_without_support(tmp_path, monkeypatch, field):
    config = tmp_path / "gemini.json"
    config.write_text(json.dumps({"name": "gemini", "command": "gemini", field: ["x"]}))
    monkeypatch.setenv("CLI_CLIENTS_CONFIG_PATH", str(config))

    with pytest.raises(RegistryLoadError, match=f"CLI 'gemini' does not support {field}"):
        ClinkRegistry()


@pytest.mark.asyncio
async def test_an_agent_without_support_refuses_the_settings(fake_cli):
    """The tool checks first; the agent also refuses a setting that it cannot pass, instead of dropping it."""
    client = ClinkRegistry().get_client("gemini")

    with pytest.raises(CLIAgentError, match="does not take a per-call model"):
        await create_agent(client).run(
            role=client.get_role("default"), prompt="hi", files=[], images=[], model="gemini-2.5-pro"
        )
    assert fake_cli.runs() == []


@pytest.mark.asyncio
async def test_a_follow_up_on_another_cli_can_clear_the_inherited_model(fake_cli):
    """A follow-up takes cli_model from the thread's first call; gemini rejects it, and "" clears it."""
    result = await handle_call_tool("clink", {"prompt": "a", "cli_name": "codex", "cli_model": ALLOWED_MODEL})
    thread_id = json.loads(result[0].text)["continuation_offer"]["continuation_id"]

    with pytest.raises(ToolExecutionError) as error:
        await handle_call_tool("clink", {"prompt": "b", "cli_name": "gemini", "continuation_id": thread_id})
    assert 'can clear it with cli_model: ""' in error_content(error)

    await handle_call_tool(
        "clink", {"prompt": "b", "cli_name": "gemini", "continuation_id": thread_id, "cli_model": ""}
    )
    assert fake_cli.last_run()["program"] == "gemini"
