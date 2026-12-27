"""Qwen4 (#64) and the Inkling family (#69): catalog entries, the Tinker serving provider, the Qwen base URL
override, and exact local model tags. Offline tests only.
"""

import json
import logging
from pathlib import Path

import httpx
import pytest

from providers.shared import ProviderType

CONF = Path(__file__).resolve().parents[1] / "conf"


def _models(filename):
    return {m["model_name"]: m for m in json.loads((CONF / filename).read_text())["models"]}


def test_qwen4_and_inkling_scores_follow_the_aa_ladder():
    # Inkling and Inkling Small: AA Index v5.0.2 (read 2026-12-11), v5.0.1 ladder. Since 2026-12-27 the Qwen4 and
    # Inkling 2 entries carry AA Index v5.1.1 values and follow the v5.1.1 ladder. One row -> that value; only
    # xhigh -> xhigh minus the median xhigh-to-high gap (ESTIMATE: 2 on v5.0.2, 2.6 on v5.1.1).
    expected = {
        ("qwen_models.json", "qwen4-max"): (18, 39, "v5.1.1"),
        ("qwen_models.json", "qwen4-35b-a3b"): (13, 21.4, "v5.1.1"),
        ("openrouter_models.json", "qwen/qwen4-max"): (18, 39, "v5.1.1"),
        ("openrouter_models.json", "qwen/qwen4-35b-a3b"): (13, 21.4, "v5.1.1"),
        ("openrouter_models.json", "thinkingmachines/inkling"): (9, 11, "v5.0.2"),
        ("openrouter_models.json", "thinkingmachines/inkling-small"): (8, 10, "v5.0.2"),
        ("openrouter_models.json", "thinkingmachines/inkling-2-small"): (16, 28, "v5.1.1"),
        ("openrouter_models.json", "thinkingmachines/inkling-2-mini"): (13, 19, "v5.1.1"),
        ("tinker_models.json", "thinkingmachines/Inkling-2-Small:peft:262144:serving"): (16, 28, "v5.1.1"),
        ("tinker_models.json", "thinkingmachines/Inkling-2-Mini:peft:262144:serving"): (13, 19, "v5.1.1"),
        ("tinker_models.json", "Qwen/Qwen4-35B-A3B:peft:262144:serving"): (13, 21.4, "v5.1.1"),
    }
    for (conf, name), (score, anchor, version) in expected.items():
        entry = _models(conf)[name]
        assert entry["intelligence_score"] == score, name
        assert entry["aa_index"] == anchor, name
        assert version in entry["description"], name
        if "xhigh" in entry["aa_index_by_effort"] and "high" not in entry["aa_index_by_effort"]:
            assert "ESTIMATE" in entry["description"], name


def test_existing_qwen_aliases_are_unchanged():
    native = _models("qwen_models.json")
    assert "qwen" in native["qwen3.8-max"]["aliases"]
    assert "qwen-max" in native["qwen3.8-max-0902"]["aliases"]
    assert "qwen-flash" in native["qwen3.8-flash"]["aliases"]
    assert native["qwen4-max"]["aliases"] == ["qwen4"]
    orm = _models("openrouter_models.json")
    assert {"qwen", "qwen-max"} <= set(orm["qwen/qwen3.8-max-0902"]["aliases"])


def test_openrouter_effort_levels_are_the_live_confirmed_ones():
    orm = _models("openrouter_models.json")
    all_levels = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
    for name in (
        "qwen/qwen4-max",
        "qwen/qwen4-35b-a3b",
        "thinkingmachines/inkling",
        "thinkingmachines/inkling-small",
        "thinkingmachines/inkling-2-mini",
    ):
        assert orm[name]["effort_levels"] == all_levels, name
        assert "Live-tested through OpenRouter on 2026-12-11" in orm[name]["description"]
    # Inkling 2 Small returned HTTP 400 for "none" (reasoning is mandatory), so it does not declare it.
    assert orm["thinkingmachines/inkling-2-small"]["effort_levels"] == all_levels[1:]


def test_native_routes_send_no_effort_until_a_live_call_confirms_it():
    for conf, names in (("qwen_models.json", ["qwen4-max", "qwen4-35b-a3b"]), ("tinker_models.json", None)):
        models = _models(conf)
        for name in names or models:
            assert "effort_levels" not in models[name], name


def test_route_specific_capabilities():
    tinker = _models("tinker_models.json")
    # Tinker serving ignores JSON schemas and accepts images for Inkling 2 only.
    assert all(m["supports_json_mode"] is False for m in tinker.values())
    assert tinker["Qwen/Qwen4-35B-A3B:peft:262144:serving"]["supports_images"] is False
    assert tinker["thinkingmachines/Inkling-2-Mini:peft:262144:serving"]["supports_images"] is True
    assert all(m["context_window"] == 262144 for m in tinker.values())
    orm = _models("openrouter_models.json")
    assert orm["thinkingmachines/inkling"]["supports_json_mode"] is False  # no response_format on OpenRouter
    assert orm["thinkingmachines/inkling-2-mini"]["supports_json_mode"] is True
    mini = orm["thinkingmachines/inkling-2-mini"]["description"]
    assert "3.4B active" in mini and "5.4B effective active" in mini  # the model card resolves 3.4B vs 5.4B


def test_bare_inkling_aliases_prefer_tinker_when_its_key_is_set():
    from providers.registry import ModelProviderRegistry

    order = ModelProviderRegistry.PROVIDER_PRIORITY_ORDER
    assert order.index(ProviderType.TINKER) < order.index(ProviderType.OPENROUTER)
    tinker_aliases = {a for m in _models("tinker_models.json").values() for a in m["aliases"]}
    or_aliases = {a for m in _models("openrouter_models.json").values() for a in m["aliases"]}
    assert {"inkling-2-small", "inkling-2-mini"} <= tinker_aliases & or_aliases
    assert "qwen4-35b-a3b" not in tinker_aliases  # the bare Qwen4 alias stays with the Qwen and OpenRouter routes


# --------------------------------------------------------------------------------------------------
# Tinker provider
# --------------------------------------------------------------------------------------------------


def _tinker(monkeypatch, handler=None, conf=None, tmp_path=None):
    from providers.tinker import TinkerModelProvider

    if conf is not None:
        path = tmp_path / "tinker_models.json"
        path.write_text(json.dumps({"models": conf}))
        monkeypatch.setenv("TINKER_MODELS_CONFIG_PATH", str(path))
        TinkerModelProvider.reload_registry()
    provider = TinkerModelProvider("tinker-test-key")
    if handler is not None:
        provider._test_transport = httpx.MockTransport(handler)
    return provider


@pytest.fixture
def _reset_tinker_registry():
    from providers.tinker import TinkerModelProvider

    yield
    TinkerModelProvider.reload_registry()


def _ok(request):
    _ok.last = request
    return httpx.Response(
        200,
        json={
            "id": "t1",
            "object": "chat.completion",
            "created": 1,
            "model": "x",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    )


def test_tinker_default_url_alias_and_exact_serving_id(monkeypatch):
    monkeypatch.delenv("TINKER_BASE_URL", raising=False)
    provider = _tinker(monkeypatch, _ok)
    assert provider.base_url == "https://serving.thinkingmachines.dev/prod/oai/api/v1"
    assert provider.get_provider_type() == ProviderType.TINKER
    response = provider.generate_content("hi", "inkling-2-mini")
    body = json.loads(_ok.last.content)
    assert body["model"] == "thinkingmachines/Inkling-2-Mini:peft:262144:serving"
    assert "reasoning_effort" not in body  # not live-tested yet: the server default applies
    assert _ok.last.headers["authorization"] == "Bearer tinker-test-key"
    assert response.content == "pong"


def test_tinker_base_url_override(monkeypatch):
    monkeypatch.setenv("TINKER_BASE_URL", "https://example.test/oai/api/v1")
    assert _tinker(monkeypatch).base_url == "https://example.test/oai/api/v1"


def test_tinker_refuses_a_checkpoint_path_in_the_model_name(monkeypatch):
    provider = _tinker(monkeypatch)
    name = "thinkingmachines/Inkling-2-Small:peft:262144:serving;tinker://run/sampler_weights/ckpt"
    assert provider.validate_model_name(name) is False
    with pytest.raises(ValueError, match="checkpoint_env"):
        provider._resolve_model_name(name)


def test_tinker_fine_tune_entry_sends_the_checkpoint_from_the_environment(
    monkeypatch, tmp_path, _reset_tinker_registry
):
    conf = [
        {
            "model_name": "my-inkling-ft",
            "aliases": ["ft"],
            "serving_id": "thinkingmachines/Inkling-2-Small:peft:262144:serving",
            "checkpoint_env": "TINKER_CKPT_FT",
            "context_window": 262144,
            "max_output_tokens": 8192,
            "supports_images": True,
        }
    ]
    monkeypatch.setenv("TINKER_CKPT_FT", "tinker://abc-123/sampler_weights/ft-1")
    provider = _tinker(monkeypatch, _ok, conf, tmp_path)
    provider.generate_content("hi", "ft")
    assert json.loads(_ok.last.content)["model"] == (
        "thinkingmachines/Inkling-2-Small:peft:262144:serving;tinker://abc-123/sampler_weights/ft-1"
    )

    monkeypatch.delenv("TINKER_CKPT_FT")
    with pytest.raises(ValueError, match="TINKER_CKPT_FT"):
        provider.generate_content("hi", "ft")


def test_tinker_checkpoint_paths_are_redacted_from_sdk_logs(caplog):
    from providers.tinker import _install_redaction

    _install_redaction()
    logger = logging.getLogger("openai._base_client")
    with caplog.at_level(logging.DEBUG, logger="openai._base_client"):
        logger.debug("Request options: %s", {"json_data": {"model": "x:serving;tinker://abc/sampler_weights/s"}})
    assert "tinker://abc" not in caplog.text
    assert "tinker://<redacted>" in caplog.text


# --------------------------------------------------------------------------------------------------
# Qwen base URL; custom provider tags
# --------------------------------------------------------------------------------------------------


def test_qwen_base_url_default_and_override(monkeypatch):
    from providers.qwen import QwenModelProvider

    monkeypatch.delenv("DASHSCOPE_BASE_URL", raising=False)
    assert QwenModelProvider("k").base_url == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    monkeypatch.setenv("DASHSCOPE_BASE_URL", "https://ap-southeast-1.maas.qwencloudapi.com/compatible-mode/v1")
    assert QwenModelProvider("k").base_url == "https://ap-southeast-1.maas.qwencloudapi.com/compatible-mode/v1"
    caps = QwenModelProvider("k").get_capabilities("qwen4")
    assert caps.model_name == "qwen4-max"


def test_custom_provider_keeps_the_quantization_tag(monkeypatch, tmp_path):
    from providers.custom import CustomProvider

    path = tmp_path / "custom_models.json"
    path.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "model_name": "qwen4",
                        "aliases": ["local-qwen4"],
                        "context_window": 262144,
                        "max_output_tokens": 32768,
                        "supports_images": True,
                    }
                ]
            }
        )
    )
    monkeypatch.setenv("CUSTOM_MODELS_CONFIG_PATH", str(path))
    monkeypatch.setattr(CustomProvider, "_registry", None)
    try:
        provider = CustomProvider(api_key="", base_url="http://localhost:11434/v1")
        assert provider._resolve_model_name("qwen4:35b-a3b-q8_0") == "qwen4:35b-a3b-q8_0"
        caps = provider.get_capabilities("qwen4:35b-a3b-q8_0")
        assert caps.model_name == "qwen4:35b-a3b-q8_0"  # the exact tag
        assert caps.context_window == 262144  # with the untagged entry's limits
        assert provider._resolve_model_name("local-qwen4") == "qwen4"
    finally:
        monkeypatch.setattr(CustomProvider, "_registry", None)


# --------------------------------------------------------------------------------------------------
# The shared effort helper with real and mocked capabilities
# --------------------------------------------------------------------------------------------------


def test_apply_reasoning_effort_ignores_mock_attributes():
    from unittest.mock import MagicMock

    from providers.shared.effort import apply_reasoning_effort

    params = {}
    apply_reasoning_effort(params, "high", MagicMock())
    assert params == {"reasoning_effort": "high"}
