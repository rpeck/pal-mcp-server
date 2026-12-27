"""Cross-cutting wiring + coverage invariants for the native open-model providers.

These lock the gaps an adhd audit surfaced: four-registry bijection, natives-before-OpenRouter
ordering, cross-route score pinning, per-model conf well-formedness, vision flags, key-gating, and
the local R1 distills. They are route-independent (load conf JSON directly) so they never make a
network call.
"""

import json
from pathlib import Path

import pytest

from providers.registry import ModelProviderRegistry
from providers.shared import ProviderType
from utils.model_restrictions import ModelRestrictionService

CONF = Path(__file__).resolve().parents[1] / "conf"

# The 8 native OpenAI-compatible providers added in this batch: (ProviderType, env var, conf filename).
NATIVE_VENDORS = [
    (ProviderType.DEEPSEEK, "DEEPSEEK_API_KEY", "deepseek_models.json"),
    (ProviderType.QWEN, "DASHSCOPE_API_KEY", "qwen_models.json"),
    (ProviderType.ZAI, "ZAI_API_KEY", "zai_models.json"),
    (ProviderType.MOONSHOT, "MOONSHOT_API_KEY", "moonshot_models.json"),
    (ProviderType.MINIMAX, "MINIMAX_API_KEY", "minimax_models.json"),
    (ProviderType.MISTRAL, "MISTRAL_API_KEY", "mistral_models.json"),
    (ProviderType.NVIDIA, "NVIDIA_API_KEY", "nvidia_models.json"),
    (ProviderType.PERPLEXITY, "PERPLEXITY_API_KEY", "perplexity_models.json"),
    (ProviderType.TINKER, "TINKER_API_KEY", "tinker_models.json"),
]

# Native model -> OpenRouter mirror model whose intelligence_score must stay identical (score pinning).
SCORE_PINS = [
    ("deepseek_models.json", "deepseek-v4-pro", "deepseek/deepseek-v4-pro"),
    ("deepseek_models.json", "deepseek-v4-flash", "deepseek/deepseek-v4-flash"),
    ("deepseek_models.json", "deepseek-reasoner", "deepseek/deepseek-r1-0528"),
    ("qwen_models.json", "qwen3.8-flash", "qwen/qwen3.8-flash"),
    ("zai_models.json", "glm-5.3", "z-ai/glm-5.3"),
    ("zai_models.json", "glm-5.3-flash", "z-ai/glm-5.3-flash"),
    ("moonshot_models.json", "kimi-k3", "moonshotai/kimi-k3"),
    ("minimax_models.json", "MiniMax-M3", "minimax/minimax-m3"),
    ("anthropic_models.json", "claude-fable-5-1", "anthropic/claude-fable-5.1"),
    ("deepseek_models.json", "deepseek-flash", "deepseek/deepseek-v4.1-flash-1214"),
    ("nvidia_models.json", "nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-super-vl"),
    ("qwen_models.json", "qwen3.8-max-0902", "qwen/qwen3.8-max-0902"),
    ("openai_models.json", "gpt-6-astra", "openai/gpt-6-astra"),
    ("anthropic_models.json", "claude-opus-5-5", "anthropic/claude-opus-5.5"),
    ("anthropic_models.json", "claude-sonnet-5-5", "anthropic/claude-sonnet-5.5"),
    ("openai_models.json", "gpt-6.1-sol", "openai/gpt-6.1-sol"),
    ("openai_models.json", "gpt-6-luna", "openai/gpt-6-luna"),
    ("xai_models.json", "grok-4.7", "x-ai/grok-4.7"),
    ("anthropic_models.json", "claude-haiku-5-5", "anthropic/claude-haiku-5.5"),
    ("gemini_models.json", "gemini-4-argon", "google/gemini-4-argon"),
    ("openai_models.json", "gpt-6.1-terra", "openai/gpt-6.1-terra"),
    ("moonshot_models.json", "kimi-k3.1-pro", "moonshotai/kimi-k3.1-pro"),
    ("minimax_models.json", "MiniMax-M3.1-Flash", "minimax/minimax-m3.1-flash"),
    ("anthropic_models.json", "claude-fable-5-2", "anthropic/claude-fable-5.2"),
    ("gemini_models.json", "gemini-4-carbon", "google/gemini-4-carbon"),
    ("zai_models.json", "glm-5.3-flash", "z-ai/glm-5.3-flash"),
    ("gemini_models.json", "gemini-4-neon", "google/gemini-4-neon"),
    ("gemini_models.json", "gemini-4-hydrogen", "google/gemini-4-hydrogen"),
    ("qwen_models.json", "qwen4-max", "qwen/qwen4-max"),
    ("qwen_models.json", "qwen4-35b-a3b", "qwen/qwen4-35b-a3b"),
    ("tinker_models.json", "thinkingmachines/Inkling-2-Small:peft:262144:serving", "thinkingmachines/inkling-2-small"),
    ("tinker_models.json", "thinkingmachines/Inkling-2-Mini:peft:262144:serving", "thinkingmachines/inkling-2-mini"),
    ("tinker_models.json", "Qwen/Qwen4-35B-A3B:peft:262144:serving", "qwen/qwen4-35b-a3b"),
    ("anthropic_models.json", "claude-opus-5-6", "anthropic/claude-opus-5.6"),
    ("anthropic_models.json", "claude-sonnet-5-6", "anthropic/claude-sonnet-5.6"),
    ("openai_models.json", "gpt-6.3-astra", "openai/gpt-6.3-astra"),
    ("gemini_models.json", "gemini-helium", "google/gemini-helium"),
    ("minimax_models.json", "MiniMax-M4", "minimax/minimax-m4"),
    ("zai_models.json", "glm-5.4", "z-ai/glm-5.4"),
    ("mistral_models.json", "mistral-5-flash", "mistralai/mistral-5-flash"),
    ("mistral_models.json", "mistral-5-nano", "mistralai/mistral-5-nano"),
    ("mistral_models.json", "mistral-large-4", "mistralai/mistral-large-4-0"),
]


def _models(filename):
    return {m["model_name"]: m for m in json.loads((CONF / filename).read_text())["models"]}


def _or_scores():
    return {
        m["model_name"]: m.get("intelligence_score")
        for m in json.loads((CONF / "openrouter_models.json").read_text())["models"]
    }


@pytest.mark.parametrize("ptype,env_var,conf", NATIVE_VENDORS)
def test_providertype_wired_in_all_registries(ptype, env_var, conf, monkeypatch):
    # Bijection: each new ProviderType must appear in priority order, both restriction maps, and the
    # registry key map (a member wired into one place but missing from another breaks resolution).
    assert ptype in ModelProviderRegistry.PROVIDER_PRIORITY_ORDER, f"{ptype} missing from PROVIDER_PRIORITY_ORDER"
    assert ptype in ModelRestrictionService.ENV_VARS, f"{ptype} missing from ENV_VARS"
    assert ptype in ModelRestrictionService.DISALLOWED_ENV_VARS, f"{ptype} missing from DISALLOWED_ENV_VARS"
    monkeypatch.setenv(env_var, "sentinel-key")
    assert ModelProviderRegistry._get_api_key_for_provider(ptype) == "sentinel-key", f"{ptype} key map wrong/absent"


@pytest.mark.parametrize("ptype,env_var,conf", NATIVE_VENDORS)
def test_native_ranks_before_openrouter(ptype, env_var, conf):
    order = ModelProviderRegistry.PROVIDER_PRIORITY_ORDER
    assert order.index(ptype) < order.index(ProviderType.OPENROUTER), f"{ptype} must rank before OpenRouter"


def test_env_var_names_unique():
    names = [env for _, env, _ in NATIVE_VENDORS]
    assert len(names) == len(set(names)), "duplicate/typo-shadowed API-key env var names"


@pytest.mark.parametrize("conf,native_model,or_model", SCORE_PINS)
def test_cross_route_score_pinning(conf, native_model, or_model):
    native = _models(conf)
    assert native_model in native, f"{native_model} missing from {conf}"
    or_scores = _or_scores()
    assert or_model in or_scores, f"{or_model} missing from openrouter_models.json"
    assert (
        native[native_model]["intelligence_score"] == or_scores[or_model]
    ), f"score drift: {native_model} != {or_model}"
    assert native[native_model].get("aa_index") == _orm()[or_model].get("aa_index"), f"aa_index drift: {native_model}"
    assert native[native_model].get("aa_index_by_effort") == _orm()[or_model].get(
        "aa_index_by_effort"
    ), f"aa_index_by_effort drift: {native_model}"
    assert native[native_model].get("aa_index_version") == _orm()[or_model].get(
        "aa_index_version"
    ), f"aa_index_version drift: {native_model}"


@pytest.mark.parametrize("ptype,env_var,conf", NATIVE_VENDORS)
def test_conf_well_formed(ptype, env_var, conf):
    models = _models(conf)
    assert models, f"{conf} has no models"
    seen_aliases = {}
    for name, m in models.items():
        assert m.get("context_window", 0) > 0, f"{name}: context_window must be > 0"
        assert m.get("max_output_tokens", 0) > 0, f"{name}: max_output_tokens must be > 0"
        assert 1 <= m.get("intelligence_score", 0) <= 20, f"{name}: score out of range"
        assert m.get("aliases"), f"{name}: must declare at least one alias"
        assert isinstance(m.get("supports_images"), bool), f"{name}: supports_images must be an explicit bool"
        for a in m["aliases"]:
            assert (
                a.lower() not in seen_aliases
            ), f"{conf}: duplicate alias '{a}' ({name} vs {seen_aliases.get(a.lower())})"
            seen_aliases[a.lower()] = name


def test_vision_flags_explicit():
    ds = _models("deepseek_models.json")
    assert ds["deepseek-v4-flash-vision-exp"]["supports_images"] is True
    assert ds["deepseek-v4-pro"]["supports_images"] is False  # non-vision must NOT claim images
    orm = {m["model_name"]: m for m in json.loads((CONF / "openrouter_models.json").read_text())["models"]}
    assert orm["deepseek/deepseek-v4-flash-vision-exp"]["supports_images"] is True


def test_qwen38_flash_present_both_routes():
    # Production Qwen3.8 Flash: multimodal on both routes, and the bare "qwen-flash" alias now points
    # at it (newest production Flash), the same convention as glm-flash -> glm-5.3-flash.
    native = _models("qwen_models.json")
    assert "qwen3.8-flash" in native, "qwen3.8-flash missing from qwen_models.json"
    assert native["qwen3.8-flash"]["supports_images"] is True
    assert "qwen-flash" in native["qwen3.8-flash"]["aliases"]

    orm = {m["model_name"]: m for m in json.loads((CONF / "openrouter_models.json").read_text())["models"]}
    assert "qwen/qwen3.8-flash" in orm, "qwen/qwen3.8-flash missing from openrouter_models.json"
    assert orm["qwen/qwen3.8-flash"]["supports_images"] is True
    assert "qwen-flash" in orm["qwen/qwen3.8-flash"]["aliases"]
    # The bare alias must not still hang off the older 3.6 mirror (duplicate-alias collision).
    assert "qwen-flash" not in orm["qwen/qwen3.6-flash"]["aliases"]


def test_fable_5_1_present_both_routes():
    # Claude Fable 5.1: native claude-fable-5-1 + OpenRouter mirror, score 19. The bare "fable" alias moved to
    # Fable 5.2 (newest-wins), so 5.1 keeps only its versioned aliases.
    a = _models("anthropic_models.json")
    assert a["claude-fable-5-1"]["intelligence_score"] == 19
    assert "fable" not in a["claude-fable-5-1"]["aliases"], "bare 'fable' must move to Fable 5.2"
    assert "fable" not in a["claude-fable-5"]["aliases"], "bare 'fable' must move off Fable 5"

    orm = {m["model_name"]: m for m in json.loads((CONF / "openrouter_models.json").read_text())["models"]}
    assert "anthropic/claude-fable-5.1" in orm
    assert orm["anthropic/claude-fable-5.1"]["intelligence_score"] == 19
    assert "fable" not in orm["anthropic/claude-fable-5.1"]["aliases"]
    assert "fable" not in orm["anthropic/claude-fable-5"]["aliases"]


def test_qwen38_max_0902_native_present():
    # Production Qwen3.8-Max-0902 snapshot on DashScope (no OpenRouter mirror yet); the bare "qwen-max"
    # alias now points at it. Score held at the base Max tier (17) since no distinct AA Index exists.
    q = _models("qwen_models.json")
    assert "qwen3.8-max-0902" in q, "qwen3.8-max-0902 missing from qwen_models.json"
    assert q["qwen3.8-max-0902"]["intelligence_score"] == 17
    assert "qwen-max" in q["qwen3.8-max-0902"]["aliases"]
    assert "qwen-max" not in q["qwen3.8-max"]["aliases"], "bare 'qwen-max' must move off base Max"


def test_local_r1_distills_present_and_scored():
    custom = _models("custom_models.json")
    expected = {
        "deepseek-r1:1.5b": 6,
        "deepseek-r1:7b": 7,
        "deepseek-r1:8b": 8,
        "deepseek-r1:14b": 9,
        "deepseek-r1:32b": 10,
    }
    for name, score in expected.items():
        assert name in custom, f"local distill {name} missing"
        assert custom[name]["intelligence_score"] == score
        assert custom[name]["supports_extended_thinking"] is True
    assert "deepseek-r1:70b" not in custom, "70B distill must be excluded (OOMs a single local box)"


@pytest.mark.parametrize("ptype,env_var,conf", NATIVE_VENDORS)
def test_dormant_without_key(ptype, env_var, conf, monkeypatch):
    # Key-gating: with the env var unset, the registry must not hand back an initialized provider.
    monkeypatch.delenv(env_var, raising=False)
    ModelProviderRegistry.reset_for_testing()
    from importlib import import_module

    module_name = {
        ProviderType.DEEPSEEK: "providers.deepseek",
        ProviderType.QWEN: "providers.qwen",
        ProviderType.ZAI: "providers.zai",
        ProviderType.MOONSHOT: "providers.moonshot",
        ProviderType.MINIMAX: "providers.minimax",
        ProviderType.MISTRAL: "providers.mistral",
        ProviderType.NVIDIA: "providers.nvidia",
        ProviderType.PERPLEXITY: "providers.perplexity",
        ProviderType.TINKER: "providers.tinker",
    }[ptype]
    cls = next(v for k, v in vars(import_module(module_name)).items() if k.endswith("ModelProvider"))
    ModelProviderRegistry.register_provider(ptype, cls)
    assert ModelProviderRegistry.get_provider(ptype) is None, f"{ptype} initialized without a key"
    ModelProviderRegistry.reset_for_testing()


def test_every_native_provider_has_a_deferred_live_test():
    # "Deferred but present": each native provider must carry a (skipif-no-key) live test, so a missing
    # key is an explicit skip, never a silently-absent provider.
    from tests.test_native_provider_live import LIVE_VENDORS

    covered = {ptype for ptype, *_ in LIVE_VENDORS}
    expected = {ptype for ptype, *_ in NATIVE_VENDORS}
    assert covered == expected, f"native providers without a deferred live test: {expected - covered}"


# --------------------------------------------------------------------------------------------------
# 2026-09 re-anchor: scores mapped to the Artificial Analysis Intelligence Index v4.3 (2026-09-11),
# plus the models added in that pass.
# --------------------------------------------------------------------------------------------------


def _orm():
    return {m["model_name"]: m for m in json.loads((CONF / "openrouter_models.json").read_text())["models"]}


def test_gpt6_astra_present_both_routes():
    # OpenAI GPT-6 Astra: AA Index v5 55 at high -> score 20.
    native = _models("openai_models.json")
    assert native["gpt-6-astra"]["intelligence_score"] == 20
    # The bare "astra" alias moved to GPT-6.3 Astra on 2026-12-27 (newest wins).
    assert "astra" not in native["gpt-6-astra"]["aliases"]
    assert "astra" in native["gpt-6.3-astra"]["aliases"]
    # OpenAI's API has no gpt-6-astra-pro model ID: pro is reasoning.mode=pro on GPT-6 Astra.
    assert "gpt-6-astra-pro" not in native

    orm = _orm()
    assert orm["openai/gpt-6-astra"]["intelligence_score"] == 20
    # The OpenRouter -pro preset exists, but it spends far more tokens, so it is explicit-only.
    pro = orm["openai/gpt-6-astra-pro"]
    assert pro["auto_selectable"] is False
    assert "astra-pro" in pro["aliases"]


def test_deepseek_flash_is_the_api_model_id_and_tracks_the_1214_build():
    # DeepSeek's API serves V4.1 Flash only as "deepseek-flash" (no "deepseek-v4.1-flash" ID), and PAL sends the
    # canonical model_name, so the native entry must be named deepseek-flash. The old name stays as an alias.
    ds = _models("deepseek_models.json")
    flash = ds["deepseek-flash"]
    assert "deepseek-v4.1-flash" not in ds
    assert {"deepseek", "deepseek-v4.1-flash", "deepseek-v4.1-flash-1214"} <= set(flash["aliases"])
    # Since 2026-12 the API serves the 1214 build as deepseek-flash: AA v5.1.1 37 at high (read 2026-12-27).
    assert "deepseek-v4.1-flash-1017" not in flash["aliases"]
    assert flash["intelligence_score"] == 18
    assert flash["aa_index_by_effort"] == {"high": 37, "max": 40}
    assert flash["aa_index_version"] == "5.1.1"
    assert flash["supports_images"] is True
    assert "deepseek" not in ds["deepseek-v4-pro"]["aliases"]
    assert "deepseek-flash" not in ds["deepseek-v4-flash"]["aliases"]
    # The retired entries must say so, so nobody treats them as current.
    assert "RETIRED" in ds["deepseek-v4-flash"]["description"]
    assert "RETIRED" in ds["deepseek-v4-flash-vision-exp"]["description"]
    # The API serves the 1214 build under the retired names too.
    assert "1214" in ds["deepseek-v4-flash"]["description"]
    assert "1214" in ds["deepseek-v4-flash-vision-exp"]["description"]
    # DeepSeek kept V4 Pro running past 2026-09-14 instead of rerouting it.
    assert "DEPRECATED" not in ds["deepseek-v4-pro"]["description"]

    orm = _orm()
    assert {"deepseek", "deepseek-flash"} <= set(orm["deepseek/deepseek-v4.1-flash-1214"]["aliases"])
    assert orm["deepseek/deepseek-v4.1-flash-1017"]["aliases"] == ["deepseek-v4.1-flash-1017"]
    assert orm["deepseek/deepseek-v4.1-flash"]["aliases"] == ["deepseek-v4.1-flash"]
    assert orm["deepseek/deepseek-v4.1-flash"]["intelligence_score"] == 13


def test_qwen38_max_0902_openrouter_mirror():
    # The 0902 snapshot reached OpenRouter, so the mirror exists and is score-pinned to the native entry.
    orm = _orm()
    assert "qwen/qwen3.8-max-0902" in orm
    assert orm["qwen/qwen3.8-max-0902"]["intelligence_score"] == 17
    assert "qwen-max" in orm["qwen/qwen3.8-max-0902"]["aliases"]
    # OpenRouter does not serve qwen/qwen3.8-max, so its aliases point to the 0902 snapshot.
    assert {"qwen", "qwen3.8-max"} <= set(orm["qwen/qwen3.8-max-0902"]["aliases"])
    assert "qwen/qwen3.8-max" not in orm


def test_reanchor_top_of_catalog():
    # The re-anchor must leave a single coherent top: GPT-6 Astra at 20 (AA v5 55), Fable 5.1 at 19 (47),
    # and no legacy model left above them.
    a = _models("anthropic_models.json")
    o = _models("openai_models.json")
    assert a["claude-fable-5-1"]["intelligence_score"] == 19
    assert o["gpt-6-astra"]["intelligence_score"] == 20
    assert a["claude-opus-5"]["intelligence_score"] == 18
    assert o["gpt-5.6-sol"]["intelligence_score"] == 17
    # No model anywhere may exceed the top of the scale.
    import glob

    for path in glob.glob(str(CONF / "*_models.json")):
        for m in json.loads(open(path).read()).get("models", []):
            assert 1 <= m["intelligence_score"] <= 20, f"{m['model_name']} out of range in {path}"


def test_gemini_38_flash_and_family_refresh():
    # 2026-09-24 refresh. Gemini 3.8 Flash (AA 41) is the newest Flash, so it takes both the
    # "gemini-flash-latest" alias and the gated dynamic "flash" alias from 3.7.
    g = _models("gemini_models.json")
    assert g["gemini-3.8-flash"]["intelligence_score"] == 16
    assert "gemini-flash-latest" in g["gemini-3.8-flash"]["aliases"]
    assert "flash" in g["gemini-3.8-flash"]["dynamic_aliases"]
    assert "gemini-flash-latest" not in g["gemini-3.7-flash"]["aliases"]
    assert "dynamic_aliases" not in g["gemini-3.7-flash"]

    # Newest entry per open-weight family, each scored from the current AA Index.
    orm = _orm()
    expected = {
        "google/gemini-3.8-flash": 16,
        "meta/muse-spark-1.3": 17,
        "xiaomi/mimo-v2.6-pro": 16,
        "qwen/qwen3.8-27b": 12,
        "moonshotai/kimi-k2.7-code": 10,
        "nvidia/nemotron-3-ultra-550b-a55b": 9,
    }
    for name, score in expected.items():
        assert name in orm, f"{name} missing from openrouter_models.json"
        assert orm[name]["intelligence_score"] == score, f"{name}: expected {score}"

    # Bare family aliases follow newest-wins off the superseded entries.
    assert "muse" in orm["meta/muse-spark-1.3"]["aliases"]
    assert "muse" not in orm["meta/muse-spark-1.2"]["aliases"]
    assert "mimo" in orm["xiaomi/mimo-v2.6-pro"]["aliases"]
    assert "mimo" not in orm["xiaomi/mimo-v2.5-pro"]["aliases"]


def test_mimo_v26_series_complete():
    # Xiaomi announced the MiMo-V2.6 series (2026-09-22) as three models, not one. All three are
    # MIT-weight, 1M context and omnimodal. AA v5 measures Pro (30) and Flash (27); UltraSpeed is provisional.
    orm = _orm()
    expected = {
        "xiaomi/mimo-v2.6-pro": 16,  # AA Index v5 30, measured
        "xiaomi/mimo-v2.6-flash": 15,  # AA Index v5 27, measured
        "xiaomi/mimo-v2.6-pro-ultraspeed": 16,  # provisional: vendor-claimed parity with Pro
    }
    for name, score in expected.items():
        assert name in orm, f"{name} missing from openrouter_models.json"
        assert orm[name]["intelligence_score"] == score, f"{name}: expected {score}"
        assert orm[name]["supports_images"] is True, f"{name}: omnimodal, must accept images"
    # The unmeasured entry must say so, so nobody mistakes it for an AA-anchored score.
    assert "PROVISIONAL" in orm["xiaomi/mimo-v2.6-pro-ultraspeed"]["description"]
    assert "PROVISIONAL" not in orm["xiaomi/mimo-v2.6-flash"]["description"]
    # Bare family aliases stay on the flagship.
    assert "mimo" in orm["xiaomi/mimo-v2.6-pro"]["aliases"]


def test_claude_opus_55_both_routes():
    # Claude Opus 5.5 (2026-09-22) scores 58 at max effort, above Fable 5.1 and GPT-6 Astra (53).
    # The 1-20 scale tops out at 20, so all three share the top score.
    # The native bare "opus" stays on Opus 5.5 until the native Opus 5.6 route declares effort_levels; on
    # OpenRouter it moved to Opus 5.6 on 2026-12-27 (newest wins).
    a = _models("anthropic_models.json")
    assert a["claude-opus-5-5"]["intelligence_score"] == 20
    assert "opus" in a["claude-opus-5-5"]["aliases"]
    assert "opus" not in a["claude-opus-5-6"]["aliases"]
    assert "opus" not in a["claude-opus-5"]["aliases"], "bare 'opus' must move off Opus 5"

    orm = _orm()
    assert orm["anthropic/claude-opus-5.5"]["intelligence_score"] == 20
    assert "opus" in orm["anthropic/claude-opus-5.6"]["aliases"]
    assert "opus" not in orm["anthropic/claude-opus-5.5"]["aliases"]
    # On the OpenRouter route the bare alias used to hang off the legacy Opus 4.5.
    assert "opus" not in orm["anthropic/claude-opus-4.5"]["aliases"]


def test_late_september_releases():
    # Sonnet 5.5 (AA 56), GPT-6.1 Sol (52), Grok 4.7 (46), GPT-6 Luna (37) and Command A+ (13),
    # scored on the v4.3 ladder. Fork-owned bare aliases move directly; the upstream-owned "grok"
    # and OpenRouter "sonnet" aliases move only under DYNAMIC_MODEL_SELECTION.
    # The native bare "sonnet" stays on Sonnet 5.5 until the native Sonnet 5.6 route declares effort_levels; the
    # OpenRouter flag-only alias moved to Sonnet 5.6 on 2026-12-27. Grok 4.7 scores 18 on the v5.1.1 ladder.
    a = _models("anthropic_models.json")
    assert a["claude-sonnet-5-5"]["intelligence_score"] == 18
    assert "sonnet" in a["claude-sonnet-5-5"]["aliases"]
    assert "sonnet" not in a["claude-sonnet-5-6"]["aliases"]
    assert "sonnet" not in a["claude-sonnet-5"]["aliases"]

    o = _models("openai_models.json")
    assert o["gpt-6.1-sol"]["intelligence_score"] == 20
    assert o["gpt-6-luna"]["intelligence_score"] == 13
    assert "sol" in o["gpt-6.1-sol"]["aliases"] and "sol" not in o["gpt-5.6-sol"]["aliases"]
    assert "luna" in o["gpt-6-luna"]["aliases"] and "luna" not in o["gpt-5.6-luna"]["aliases"]

    x = _models("xai_models.json")
    assert x["grok-4.7"]["intelligence_score"] == 18
    assert x["grok-4.7"]["dynamic_aliases"] == ["grok"]
    assert "grok" in x["grok-4"]["aliases"], "default 'grok' target stays upstream's grok-4"

    orm = _orm()
    assert orm["anthropic/claude-sonnet-5.6"]["dynamic_aliases"] == ["sonnet"]
    assert "dynamic_aliases" not in orm["anthropic/claude-sonnet-5.5"]
    assert "sonnet" in orm["anthropic/claude-sonnet-4.5"]["aliases"]
    assert orm["x-ai/grok-4.7"]["dynamic_aliases"] == ["grok"]
    assert orm["cohere/command-a-plus"]["intelligence_score"] == 6


def test_gpt61_sol_pro_is_explicit_only():
    # GPT-6.1 Sol Pro is GPT-6.1 Sol with reasoning.mode=pro: same per-token price, far more tokens per
    # request. It must never be an auto-mode candidate, and its score stays pinned to the base model
    # until Artificial Analysis lists the pro mode.
    orm = _orm()
    pro = orm["openai/gpt-6.1-sol-pro"]
    assert pro["auto_selectable"] is False
    assert pro["intelligence_score"] == orm["openai/gpt-6.1-sol"]["intelligence_score"]
    assert "aa_index" not in pro, "no measured Index value for the pro mode yet"
    assert "PROVISIONAL" in pro["description"]


AA_EFFORT_KEYS = {"non-reasoning", "minimal", "low", "medium", "high", "xhigh", "max", "default"}


def test_aa_index_by_effort_well_formed():
    # Per-effort AA values (Phase 2 of the effort-scoring plan): valid effort keys, integer values in
    # the Index range, and "default" only for a model that has a single AA row.
    seen = 0
    for path in sorted(CONF.glob("*_models.json")):
        for m in json.loads(path.read_text()).get("models", []):
            values = m.get("aa_index_by_effort")
            if values is None:
                continue
            seen += 1
            name = f"{path.name}:{m['model_name']}"
            assert values, f"{name}: empty aa_index_by_effort"
            assert set(values) <= AA_EFFORT_KEYS, f"{name}: unknown effort key {set(values) - AA_EFFORT_KEYS}"
            assert all(isinstance(v, int) and 0 < v <= 100 for v in values.values()), f"{name}: bad value"
            if "default" in values:
                assert len(values) == 1, f"{name}: 'default' must be the only key"
    assert seen >= 40, "expected per-effort values on the measured models"


def test_october_releases():
    # Releases through 2026-10-13, scored on the max-effort ladder (Phase 3 re-scores at high).
    a = _models("anthropic_models.json")
    assert a["claude-haiku-5-5"]["intelligence_score"] == 15  # AA v5.1.1 26 (high, read 2026-12-27)
    assert "haiku" in a["claude-haiku-5-5"]["aliases"]
    assert "haiku" not in a["claude-haiku-4-5-20251001"]["aliases"]

    g = _models("gemini_models.json")
    assert g["gemini-4-argon"]["intelligence_score"] == 20  # AA v5 50 (high is AA's only row)
    assert "dynamic_aliases" not in g["gemini-4-argon"], "Argon must not take over the pro/gemini3 aliases"

    orm = _orm()
    expected = {
        "anthropic/claude-haiku-5.5": 15,
        "google/gemini-4-argon": 20,
        "meta/muse-wonder": 18,
        "mistralai/mistral-large-4-0": 15,
        "stepfun/step-5-preview": 15,
        "openai/gpt-6-luna-pro": 13,
    }
    for name, score in expected.items():
        assert orm[name]["intelligence_score"] == score, name
        assert orm[name].get("aa_index_by_effort") or name.endswith("-pro"), name
    # AA has no v5 value for Qwen3.8 2.4T, so it keeps its v4.3-based score and has no AA fields.
    assert orm["qwen/qwen3.8-2.4t-a95b"]["intelligence_score"] == 15
    assert "aa_index" not in orm["qwen/qwen3.8-2.4t-a95b"]
    # OpenRouter does not serve anthropic/claude-3.5-haiku, so "haiku" points to Haiku 5.5 with or without
    # DYNAMIC_MODEL_SELECTION.
    assert orm["anthropic/claude-haiku-5.5"]["dynamic_aliases"] == ["haiku"]
    assert "haiku" in orm["anthropic/claude-haiku-5.5"]["aliases"]
    assert "anthropic/claude-3.5-haiku" not in orm
    # Pro presets stay explicit-only.
    assert orm["openai/gpt-6-luna-pro"]["auto_selectable"] is False


def test_model_catalog_doc_is_current():
    # docs/model_catalog.md is generated from the conf files. Every measured model and every
    # explicit-only preset must appear in it; run scripts/generate_model_catalog.py after a change.
    doc = (CONF.parent / "docs" / "model_catalog.md").read_text()
    missing = []
    for path in sorted(CONF.glob("*_models.json")):
        for m in json.loads(path.read_text()).get("models", []):
            listed = m.get("aa_index_by_effort") or (
                m.get("auto_selectable") is False and "fusion" not in m["model_name"]
            )
            if listed and f"`{m['model_name']}`" not in doc:
                missing.append(f"{path.name}:{m['model_name']}")
    assert not missing, f"regenerate docs/model_catalog.md; missing: {missing}"


# AA Index (at the high-effort anchor) -> intelligence_score, one ladder per Index version. Mirrors the ladders in
# docs/model_ranking.md. An entry without aa_index_version has v5.0.1 (or v5.0.2) values and keeps the v5.0.1 ladder.
AA_LADDER_V5_0_1 = [
    (49, 20),
    (44, 19),
    (36, 18),
    (32, 17),
    (30, 16),
    (26, 15),
    (24, 14),
    (21, 13),
    (18, 12),
    (16, 11),
    (13, 10),
    (11, 9),
    (9, 8),
    (7, 7),
    (5, 6),
    (3, 5),
    (2, 4),
    (0, 3),
]
AA_LADDER_V5_1_1 = [
    (45, 20),
    (40, 19),
    (33, 18),
    (29, 17),
    (27, 16),
    (23, 15),
    (22, 14),
    (19, 13),
    (16, 12),
    (14, 11),
    (12, 10),
    (10, 9),
    (8, 8),
    (7, 7),
    (5, 6),
    (3, 5),
    (2, 4),
    (0, 3),
]
AA_LADDERS = {None: AA_LADDER_V5_0_1, "5.1.1": AA_LADDER_V5_1_1}


def _ladder(value, version=None):
    return next(score for floor, score in AA_LADDERS[version] if value >= floor)


def test_measured_scores_follow_the_high_effort_ladder():
    # Phase 3 of the effort-scoring plan: a measured model's score is ladder(AA at high), or ladder(the
    # single AA row). Without a high row the value is interpolated or estimated, and the description
    # must say so. aa_index records the anchor value in every case. The ladder is the one of the entry's
    # aa_index_version.
    for path in sorted(CONF.glob("*_models.json")):
        for m in json.loads(path.read_text()).get("models", []):
            effort = m.get("aa_index_by_effort")
            if not effort:
                continue
            name = f"{path.name}:{m['model_name']}"
            version = m.get("aa_index_version")
            assert version in AA_LADDERS, f"{name}: unknown aa_index_version {version!r}"
            anchor = effort.get("high", effort.get("default"))
            if anchor is None:
                desc = m["description"]
                assert "interpolated" in desc or "ESTIMATE" in desc, f"{name}: anchor not documented"
                anchor = m["aa_index"]
            assert m.get("aa_index") is not None and abs(m["aa_index"] - anchor) < 1, f"{name}: aa_index != anchor"
            assert m["intelligence_score"] == _ladder(anchor, version), f"{name}: score != ladder({anchor}, {version})"


def test_v5_1_1_entries_use_the_v5_1_1_ladder():
    # The 2026-12-27 refresh: every entry with aa_index_version 5.1.1 is scored on the v5.1.1 ladder from its
    # aa_index (the ChatGPT-plan entries carry aa_index without aa_index_by_effort), and its description cites v5.1.1.
    seen = 0
    for path in sorted(CONF.glob("*_models.json")):
        for m in json.loads(path.read_text()).get("models", []):
            if m.get("aa_index_version") != "5.1.1":
                continue
            seen += 1
            name = f"{path.name}:{m['model_name']}"
            assert m.get("aa_index") is not None, f"{name}: aa_index_version without aa_index"
            assert m["intelligence_score"] == _ladder(m["aa_index"], "5.1.1"), f"{name}: score != v5.1.1 ladder"
            assert "v5.1.1" in m["description"], f"{name}: description must cite Index v5.1.1"
    assert seen >= 65, f"expected the re-scored and new entries on v5.1.1, found {seen}"


# Entries that AA has not measured on Index v5.1.1 (read 2026-12-27): they keep their v5.0.1 (or v5.0.2) values
# and the v5.0.1 ladder, so they must not carry a version field.
AA_NOT_RERUN_ON_V5_1_1 = [
    "anthropic_models.json:claude-fable-5-1",
    "chatgpt_models.json:chatgpt/gpt-6-astra",
    "chatgpt_models.json:chatgpt/gpt-6.1-sol",
    "chatgpt_models.json:chatgpt/gpt-6.2-astra",
    "deepseek_models.json:deepseek-v4-pro",
    "gemini_models.json:gemini-3.5-flash-lite",
    "gemini_models.json:gemini-3.8-flash",
    "gemini_models.json:gemini-4-argon",
    "minimax_models.json:MiniMax-M3",
    "minimax_models.json:MiniMax-M3.1-Flash",
    "mistral_models.json:mistral-small-2603",
    "openai_models.json:gpt-6-astra",
    "openai_models.json:gpt-6.1-sol",
    "openrouter_models.json:anthropic/claude-fable-5.1",
    "openrouter_models.json:deepseek/deepseek-v4-pro",
    "openrouter_models.json:deepseek/deepseek-v4.1-flash-1017",
    "openrouter_models.json:google/gemini-3.8-flash",
    "openrouter_models.json:google/gemini-4-argon",
    "openrouter_models.json:google/gemma-4-31b-it",
    "openrouter_models.json:meta/muse-ember",
    "openrouter_models.json:meta/muse-spark-open",
    "openrouter_models.json:minimax/minimax-m3",
    "openrouter_models.json:minimax/minimax-m3.1-flash",
    "openrouter_models.json:mistralai/mistral-small-2603",
    "openrouter_models.json:nvidia/nemotron-3-ultra-550b-a55b",
    "openrouter_models.json:openai/gpt-6-astra",
    "openrouter_models.json:openai/gpt-6.1-sol",
    "openrouter_models.json:openai/gpt-oss-120b",
    "openrouter_models.json:qwen/qwen3.8-27b",
    "openrouter_models.json:qwen/qwen3.8-max-0902",
    "openrouter_models.json:stepfun/step-5-preview",
    "openrouter_models.json:thinkingmachines/inkling",
    "openrouter_models.json:thinkingmachines/inkling-small",
    "openrouter_models.json:xiaomi/mimo-v2.6-flash",
    "openrouter_models.json:z-ai/glm-5.3",
    "qwen_models.json:qwen3.8-max-0902",
    "zai_models.json:glm-5.3",
]


def test_entries_not_rerun_on_v5_1_1_keep_no_version_field():
    catalogs = {}
    for entry in AA_NOT_RERUN_ON_V5_1_1:
        conf, name = entry.split(":", 1)
        catalogs.setdefault(conf, _models(conf))
        m = catalogs[conf][name]
        assert "aa_index_version" not in m, entry
        assert m.get("aa_index") is not None, entry
        assert "has not measured this model on Index v5.1.1" in m["description"], entry
    # Every other measured entry is on v5.1.1: the two groups cover the catalog.
    listed = set(AA_NOT_RERUN_ON_V5_1_1)
    for path in sorted(CONF.glob("*_models.json")):
        for m in json.loads(path.read_text()).get("models", []):
            if m.get("aa_index") is not None and "aa_index_version" not in m:
                assert f"{path.name}:{m['model_name']}" in listed, f"{path.name}:{m['model_name']}: not re-scored"


def test_december_27_releases():
    # Models listed 2026-11-16..12-25: AA Index v5.1.1 values read 2026-12-27, scored on the v5.1.1 ladder.
    # A route declares effort_levels only after a live call confirms them (2026-12-27 probes).
    orm = _orm()
    expected_or = {
        "anthropic/claude-opus-5.6": 20,  # AA 61 at high
        "anthropic/claude-sonnet-5.6": 20,  # AA 54 at high
        "openai/gpt-6.3-astra": 20,  # AA 58 at high
        "google/gemini-helium": 20,  # AA 50 at high
        "moonshotai/kimi-k3.2-flash": 19,  # AA max 44, high estimated at 40
        "minimax/minimax-m4": 19,  # AA low 38, max 43: high interpolated at 40.5
        "deepseek/deepseek-v4.1-flash-1214": 18,  # AA 37 at high
        "z-ai/glm-5.4": 17,  # AA low 27, max 37: high interpolated at 32
        "mistralai/mistral-5-flash": 18,  # AA max 37, high estimated at 33
        "mistralai/mistral-5-nano": 17,  # AA max 34, high estimated at 30
        "meta/muse-ember-1.1": 18,  # AA 34 at high
        "meta/muse-glimmer-1.5": 16,  # AA xhigh 31, high estimated at 28.4
        "tencent/hy4-flash": 14,  # AA 22, one row
        "stepfun/step-5": 18,  # AA 37, one row
    }
    all_levels = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
    # OpenRouter: twelve routes refuse "none" (reasoning is mandatory); Hy4 Flash and DeepSeek 1214 accept it.
    accepts_none = {"tencent/hy4-flash", "deepseek/deepseek-v4.1-flash-1214"}
    for name, score in expected_or.items():
        m = orm[name]
        assert m["intelligence_score"] == score, name
        assert m["aa_index_version"] == "5.1.1", name
        assert m["effort_levels"] == (all_levels if name in accepts_none else all_levels[1:]), name
        assert "Live-tested" in m["description"], name
        assert m.get("input_price_per_m") is not None, name
    native = {
        ("anthropic_models.json", "claude-opus-5-6"): 20,
        ("anthropic_models.json", "claude-sonnet-5-6"): 20,
        ("openai_models.json", "gpt-6.3-astra"): 20,
        ("gemini_models.json", "gemini-helium"): 20,
        ("minimax_models.json", "MiniMax-M4"): 19,
        ("zai_models.json", "glm-5.4"): 17,
        ("mistral_models.json", "mistral-5-flash"): 18,
        ("mistral_models.json", "mistral-5-nano"): 17,
    }
    # Live-tested native routes: OpenAI accepts low to xhigh for GPT-6.3 Astra; Gemini Helium accepts the four
    # thinking levels. The other native routes have no key on the test machine, so they declare none.
    native_levels = {
        "gpt-6.3-astra": ["low", "medium", "high", "xhigh"],
        "gemini-helium": ["minimal", "low", "medium", "high"],
    }
    for (conf, name), score in native.items():
        m = _models(conf)[name]
        assert m["intelligence_score"] == score, name
        assert m["aa_index_version"] == "5.1.1", name
        assert m.get("effort_levels") == native_levels.get(name), name

    # Bare family aliases follow newest-wins on both routes.
    a, o, mm, z, mi = (
        _models(f)
        for f in (
            "anthropic_models.json",
            "openai_models.json",
            "minimax_models.json",
            "zai_models.json",
            "mistral_models.json",
        )
    )
    for catalog, new, old, alias in (
        (o, "gpt-6.3-astra", "gpt-6-astra", "astra"),
        (mm, "MiniMax-M4", "MiniMax-M3.1-Flash", "minimax"),
        (z, "glm-5.4", "glm-5.3", "glm"),
        (mi, "mistral-5-flash", "mistral-large-4", "mistral"),
        (orm, "anthropic/claude-opus-5.6", "anthropic/claude-opus-5.5", "opus"),
        (orm, "minimax/minimax-m4", "minimax/minimax-m3.1-flash", "minimax"),
        (orm, "z-ai/glm-5.4", "z-ai/glm-5.3", "glm"),
        (orm, "mistralai/mistral-5-flash", "mistralai/mistral-large-4-0", "mistral"),
        (orm, "deepseek/deepseek-v4.1-flash-1214", "deepseek/deepseek-v4.1-flash-1017", "deepseek"),
        (orm, "stepfun/step-5", "stepfun/step-5-preview", "step-5"),
    ):
        assert alias in catalog[new]["aliases"], (new, alias)
        assert alias not in catalog[old]["aliases"], (old, alias)
    # Without effort_levels the Anthropic provider sends a fixed thinking budget and a temperature, which current
    # Claude models reject. So the native Opus 5.6 and Sonnet 5.6 stay explicit-only, and the native bare opus and
    # sonnet aliases stay on 5.5, until a live call confirms their effort levels.
    for new, old, alias in (
        ("claude-opus-5-6", "claude-opus-5-5", "opus"),
        ("claude-sonnet-5-6", "claude-sonnet-5-5", "sonnet"),
    ):
        assert a[new]["auto_selectable"] is False, new
        assert alias in a[old]["aliases"] and alias not in a[new]["aliases"], new
    # Kimi K3.2 Flash has no native route yet, so the bare kimi alias stays on Kimi K3.1 Pro on both routes.
    assert "kimi" in orm["moonshotai/kimi-k3.1-pro"]["aliases"]
    assert "kimi" not in orm["moonshotai/kimi-k3.2-flash"]["aliases"]
    assert "kimi" in _models("moonshot_models.json")["kimi-k3.1-pro"]["aliases"]
    # AA lists only the final Step 5 now; the preview keeps its v5.0.1 value and says so.
    assert "only the final Step 5" in orm["stepfun/step-5-preview"]["description"]


# ---------------------------------------------------------------------------
# Entra ID auth: Azure OpenAI (AZURE_OPENAI_USE_ENTRA) and Claude on Azure AI Foundry (ANTHROPIC_USE_ENTRA)
# need no API key at any gate: server provider detection, registry construction, provider client.
# ---------------------------------------------------------------------------

_AZURE_ENDPOINT = "https://example.openai.azure.com"
_FOUNDRY_URL = "https://example-resource.services.ai.azure.com/anthropic"


@pytest.fixture
def azure_models_file(tmp_path, monkeypatch):
    path = tmp_path / "azure_models.json"
    path.write_text(json.dumps({"models": [{"model_name": "gpt-5.4", "deployment": "gpt54"}]}))
    monkeypatch.setenv("AZURE_MODELS_CONFIG_PATH", str(path))
    return path


@pytest.fixture
def clean_registry():
    ModelProviderRegistry.reset_for_testing()
    yield
    ModelProviderRegistry.reset_for_testing()


def test_registry_builds_azure_in_entra_mode_without_key(monkeypatch, azure_models_file, clean_registry):
    from providers.azure_openai import AzureOpenAIProvider

    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", _AZURE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_USE_ENTRA", "true")
    ModelProviderRegistry.register_provider(ProviderType.AZURE, AzureOpenAIProvider)

    provider = ModelProviderRegistry.get_provider(ProviderType.AZURE)

    assert provider is not None
    assert provider._use_entra is True
    assert provider.api_key == ""


def test_registry_azure_entra_wins_over_a_configured_key(monkeypatch, azure_models_file, clean_registry):
    # With the flag on, a leftover AZURE_OPENAI_API_KEY is never handed to the client.
    from providers.azure_openai import AzureOpenAIProvider

    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "static-key")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", _AZURE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_USE_ENTRA", "true")
    ModelProviderRegistry.register_provider(ProviderType.AZURE, AzureOpenAIProvider)

    provider = ModelProviderRegistry.get_provider(ProviderType.AZURE)

    assert provider._use_entra is True
    assert provider.api_key == ""


def test_registry_azure_stays_key_gated_when_flag_off(monkeypatch, azure_models_file, clean_registry):
    from providers.azure_openai import AzureOpenAIProvider

    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", _AZURE_ENDPOINT)
    ModelProviderRegistry.register_provider(ProviderType.AZURE, AzureOpenAIProvider)

    assert ModelProviderRegistry.get_provider(ProviderType.AZURE) is None


def test_registry_builds_anthropic_foundry_in_entra_mode_without_key(monkeypatch, clean_registry):
    from providers.anthropic import AnthropicModelProvider

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_USE_ENTRA", "true")
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_BASE_URL", _FOUNDRY_URL)
    ModelProviderRegistry.register_provider(ProviderType.ANTHROPIC, AnthropicModelProvider)

    provider = ModelProviderRegistry.get_provider(ProviderType.ANTHROPIC)

    assert provider is not None
    assert provider._use_entra is True
    assert provider._foundry_base_url == _FOUNDRY_URL
    assert provider.api_key == ""


def test_registry_skips_anthropic_entra_without_foundry_url(monkeypatch, clean_registry):
    from providers.anthropic import AnthropicModelProvider

    monkeypatch.setenv("ANTHROPIC_API_KEY", "static-key")
    monkeypatch.setenv("ANTHROPIC_USE_ENTRA", "true")
    ModelProviderRegistry.register_provider(ProviderType.ANTHROPIC, AnthropicModelProvider)

    assert ModelProviderRegistry.get_provider(ProviderType.ANTHROPIC) is None


def test_registry_anthropic_stays_key_gated_when_flag_off(monkeypatch, clean_registry):
    from providers.anthropic import AnthropicModelProvider

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_BASE_URL", _FOUNDRY_URL)
    ModelProviderRegistry.register_provider(ProviderType.ANTHROPIC, AnthropicModelProvider)

    assert ModelProviderRegistry.get_provider(ProviderType.ANTHROPIC) is None


def test_server_registers_entra_providers_without_any_api_key(monkeypatch, azure_models_file, clean_registry):
    import server

    for var in (
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "XAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "AZURE_OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "DIAL_API_KEY",
        "CUSTOM_API_URL",
        *(env for _, env, _ in NATIVE_VENDORS),
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AZURE_OPENAI_USE_ENTRA", "true")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", _AZURE_ENDPOINT)
    monkeypatch.setenv("ANTHROPIC_USE_ENTRA", "true")
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_BASE_URL", _FOUNDRY_URL)

    server.configure_providers()

    registered = ModelProviderRegistry.get_available_providers()
    assert ProviderType.AZURE in registered
    assert ProviderType.ANTHROPIC in registered
    assert ModelProviderRegistry.get_provider(ProviderType.AZURE)._use_entra is True
    assert ModelProviderRegistry.get_provider(ProviderType.ANTHROPIC)._use_entra is True


# --------------------------------------------------------------------------------------------------
# ChatGPT-plan models through the Codex CLI (no API key; opt-in with CHATGPT_ENABLED)
# --------------------------------------------------------------------------------------------------

_NO_KEY_VARS = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "XAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "DIAL_API_KEY",
    "CUSTOM_API_URL",
    *(env for _, env, _ in NATIVE_VENDORS),
)


def test_chatgpt_wired_into_priority_and_restrictions():
    order = ModelProviderRegistry.PROVIDER_PRIORITY_ORDER
    assert ProviderType.CHATGPT in order
    # OpenRouter accepts any vendor/model name, so chatgpt/<model> must be claimed before it.
    assert order.index(ProviderType.CHATGPT) < order.index(ProviderType.OPENROUTER)
    assert order.index(ProviderType.CHATGPT) < order.index(ProviderType.CUSTOM)
    assert ModelRestrictionService.ENV_VARS[ProviderType.CHATGPT] == "CHATGPT_ALLOWED_MODELS"
    assert ModelRestrictionService.DISALLOWED_ENV_VARS[ProviderType.CHATGPT] == "CHATGPT_DISALLOWED_MODELS"


def test_registry_builds_chatgpt_without_any_key(monkeypatch, clean_registry):
    from providers.chatgpt import ChatGPTModelProvider

    for var in _NO_KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    ModelProviderRegistry.register_provider(ProviderType.CHATGPT, ChatGPTModelProvider)

    provider = ModelProviderRegistry.get_provider(ProviderType.CHATGPT)

    assert isinstance(provider, ChatGPTModelProvider)
    assert provider.api_key == ""


def test_chatgpt_names_beat_openrouter_catch_all(monkeypatch, clean_registry):
    from providers.chatgpt import ChatGPTModelProvider
    from providers.openrouter import OpenRouterProvider

    monkeypatch.setenv("OPENROUTER_API_KEY", "sentinel-key")
    ModelProviderRegistry.register_provider(ProviderType.OPENROUTER, OpenRouterProvider)
    ModelProviderRegistry.register_provider(ProviderType.CHATGPT, ChatGPTModelProvider)

    provider = ModelProviderRegistry.get_provider_for_model("chatgpt/gpt-6.1-sol")

    assert provider.get_provider_type() == ProviderType.CHATGPT


def _fake_codex_on_path(monkeypatch, login_problem=None):
    import shutil

    import providers.chatgpt as chatgpt_module

    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/opt/fake/bin/codex" if name == "codex" else None)
    monkeypatch.setattr(chatgpt_module, "codex_login_problem", lambda executable: login_problem)


def test_server_registers_chatgpt_without_any_api_key(monkeypatch, clean_registry):
    import server

    for var in _NO_KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CHATGPT_ENABLED", "true")
    _fake_codex_on_path(monkeypatch)

    server.configure_providers()

    assert ProviderType.CHATGPT in ModelProviderRegistry.get_available_providers()
    assert "chatgpt/gpt-6.1-sol" in ModelProviderRegistry.get_available_models(respect_restrictions=True)


def test_server_registers_chatgpt_when_login_needs_fixing(monkeypatch, clean_registry, caplog):
    # A missing login is logged but the provider stays registered: `codex login` fixes it without a restart.
    import server

    for var in _NO_KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CHATGPT_ENABLED", "true")
    _fake_codex_on_path(monkeypatch, login_problem="the Codex CLI is not signed in (run `codex login`)")

    server.configure_providers()

    assert ProviderType.CHATGPT in ModelProviderRegistry.get_available_providers()
    assert "codex login" in caplog.text


def test_server_logs_the_chatgpt_timeouts_at_startup(monkeypatch, clean_registry, caplog):
    import logging

    import server

    for var in _NO_KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CHATGPT_ENABLED", "true")
    monkeypatch.setenv("CHATGPT_TIMEOUT_SECONDS", "900")
    _fake_codex_on_path(monkeypatch)
    # The first `import server` clears the root handlers, caplog's too, so add it again.
    root = logging.getLogger()
    added = caplog.handler not in root.handlers
    if added:
        root.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO):
            server.configure_providers()
    finally:
        if added:
            root.removeHandler(caplog.handler)

    # Check the parts, not the whole line: each new model with its own timeout adds a part (for example
    # chatgpt/gpt-6.2-astra in PR #35).
    assert "ChatGPT call timeouts: default 900s (CHATGPT_TIMEOUT_SECONDS);" in caplog.text
    assert "chatgpt/gpt-6-astra: max 3600s" in caplog.text


def test_server_skips_chatgpt_without_codex_cli(monkeypatch, clean_registry):
    import server

    monkeypatch.setenv("GEMINI_API_KEY", "sentinel-key")
    monkeypatch.setenv("CHATGPT_ENABLED", "true")
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None)

    server.configure_providers()

    assert ProviderType.CHATGPT not in ModelProviderRegistry.get_available_providers()


def test_server_leaves_chatgpt_off_by_default(monkeypatch, clean_registry):
    import server

    monkeypatch.setenv("GEMINI_API_KEY", "sentinel-key")
    _fake_codex_on_path(monkeypatch)

    server.configure_providers()

    assert ProviderType.CHATGPT not in ModelProviderRegistry.get_available_providers()


async def test_listmodels_shows_chatgpt_models(monkeypatch, clean_registry):
    import server
    from tools.listmodels import ListModelsTool

    for var in _NO_KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CHATGPT_ENABLED", "true")
    _fake_codex_on_path(monkeypatch)
    server.configure_providers()

    result = await ListModelsTool().execute({})
    content = json.loads(result[0].text)["content"]

    assert "## ChatGPT (via Codex CLI) ✅" in content
    assert "`chatgpt/gpt-6.1-sol`" in content
    # PR #35 moved the chatgpt/sol alias to GPT-6.2 Sol.
    assert "`chatgpt/sol` → `chatgpt/gpt-6.2-sol`" in content


def test_october_19_additions():
    # Models released or listed 2026-10-13..19: AA values read 2026-10-19, scored on the high-effort ladder.
    orm = _orm()
    expected = {
        "deepseek/deepseek-v4.1-flash-1017": 15,  # AA v5 high 29 (high row added after 2026-10-28)
        "meta/muse-spark-open": 13,  # AA v5 xhigh 25, high estimated at 23
        "reflection/beam-1.0-501b-a23b": 11,  # AA v5.1.1 15, one row (read 2026-12-27)
        "nvidia/nemotron-3.5-super-vl": 10,  # AA v5.1.1 13, one row (read 2026-12-27)
        "inception/mercury-3": 12,  # not measured by AA: provisional
    }
    for name, score in expected.items():
        assert orm[name]["intelligence_score"] == score, name
    # Mercury 3 waits for an AA value, and its description says so.
    assert "aa_index" not in orm["inception/mercury-3"]
    assert "PROVISIONAL" in orm["inception/mercury-3"]["description"]
    assert "diffusion" in orm["inception/mercury-3"]["description"]
    assert orm["inception/mercury-3"]["supports_images"] is False
    # New entries declare no effort_levels until a live call confirms the route accepts them.
    for name in expected:
        assert "effort_levels" not in orm[name], name

    mm = _models("minimax_models.json")
    assert mm["MiniMax-M3.1-Flash"]["intelligence_score"] == 15  # AA v5 29, one row
    # Since 2026-12-27 the bare "minimax" alias belongs to MiniMax M4 (newest wins).
    assert "minimax" in mm["MiniMax-M4"]["aliases"]
    assert "minimax" not in mm["MiniMax-M3.1-Flash"]["aliases"]
    assert "minimax" not in mm["MiniMax-M3"]["aliases"]

    # NVIDIA's own NIM API lists Nemotron 3.5 Super VL, so it has a native entry too (score-pinned above).
    nv = _models("nvidia_models.json")
    assert nv["nvidia/nemotron-3.5-super-vl-120b-a12b"]["supports_images"] is True


def test_october_26_additions():
    # Models released or listed 2026-10-20..26: AA values read 2026-10-27, scored on the high-effort ladder.
    orm = _orm()
    expected = {
        "openai/gpt-6.1-terra": 18,  # AA v5 42 at high
        "openai/gpt-6.1-terra-pro": 18,  # not measured by AA: provisional, pinned to Terra
        "moonshotai/kimi-k3.1-pro": 18,  # AA v5.1.1 max 43, high estimated at 39 (read 2026-12-27)
        "minimax/minimax-m3.1-flash": 15,  # AA v5 29, one row
    }
    for name, score in expected.items():
        assert orm[name]["intelligence_score"] == score, name
    assert orm["openai/gpt-6.1-terra-pro"]["auto_selectable"] is False
    assert "PROVISIONAL" in orm["openai/gpt-6.1-terra-pro"]["description"]
    # A live call on 2026-10-27 confirmed that OpenRouter accepts every effort level for Terra.
    assert orm["openai/gpt-6.1-terra"]["effort_levels"] == ["low", "medium", "high", "xhigh", "max"]
    for name in ("moonshotai/kimi-k3.1-pro", "minimax/minimax-m3.1-flash"):
        assert "effort_levels" not in orm[name], name

    # Bare family aliases follow newest-wins off the superseded entries, on both routes.
    oa = _models("openai_models.json")
    ms = _models("moonshot_models.json")
    assert "terra" in oa["gpt-6.1-terra"]["aliases"]
    assert "terra" not in oa["gpt-5.6-terra"]["aliases"]
    assert "effort_levels" not in oa["gpt-6.1-terra"]  # the native route is not live-tested yet
    for catalog, new, old in (
        (ms, "kimi-k3.1-pro", "kimi-k3"),
        (orm, "moonshotai/kimi-k3.1-pro", "moonshotai/kimi-k3"),
    ):
        assert "kimi" in catalog[new]["aliases"]
        assert "kimi" not in catalog[old]["aliases"]
    assert "minimax" in orm["minimax/minimax-m4"]["aliases"]
    assert "minimax" not in orm["minimax/minimax-m3.1-flash"]["aliases"]
    assert "minimax" not in orm["minimax/minimax-m3"]["aliases"]

    # Kimi K3.1 Pro Highspeed: native only, provisional at parity with K3.1 Pro, and explicit-only
    # because it costs twice as much at the same score.
    hs = ms["kimi-k3.1-pro-highspeed"]
    assert hs["intelligence_score"] == ms["kimi-k3.1-pro"]["intelligence_score"]
    assert hs["auto_selectable"] is False
    assert "aa_index" not in hs
    assert "PROVISIONAL" in hs["description"]
    assert "kimi" not in hs["aliases"]


def test_gemini_4_carbon_is_generally_available():
    # Gemini 4 Carbon had limited access from 2026-10-28 and became generally available on 2026-11-10 as
    # gemini-4-carbon (stable, paid tier). It is auto-selectable now, with an OpenRouter mirror.
    g = _models("gemini_models.json")
    carbon = g["gemini-4-carbon"]
    assert carbon["intelligence_score"] == 20
    # AA v5.1.1 values (read 2026-12-27); the benchmark values below are from v5.0.1.
    assert carbon["aa_index"] == 55 and carbon["aa_index_by_effort"] == {"low": 50, "medium": 54, "high": 55}
    assert "auto_selectable" not in carbon
    # The Gemini API models list (read 2026-11-11) gives output_token_limit 32768 for the native route.
    assert carbon["max_output_tokens"] == 32768
    assert "carbon" in carbon["aliases"]
    assert "LIMITED ACCESS" not in carbon["description"] and "UNVERIFIED" not in carbon["description"]
    assert "not live-tested" not in carbon["description"]
    for benchmark in ("FrontierCode 2.0 40.6", "Terminal-Bench 4.0 65.2", "non-hallucination 89%"):
        assert benchmark in carbon["description"]
    orc = _orm()["google/gemini-4-carbon"]
    assert "carbon" not in orc["aliases"], "the bare alias belongs to the native route"
    assert "auto_selectable" not in orc


def test_gemini_4_auto_mode_offers_carbon_and_picks_neon_for_extended_reasoning(monkeypatch):
    # Issue #14: with only a Gemini key and no allow-list, auto mode must offer Gemini 4 Carbon. Since PR #35 it
    # picks Gemini 4 Neon: both score 20, and Raymond chose Neon (2026-11-21: on AA, Neon at xhigh performs
    # better overall and costs less per task than Carbon).
    from providers.gemini import GeminiModelProvider
    from providers.registry import ModelProviderRegistry
    from providers.shared import ProviderType
    from tools.models import ToolModelCategory

    for var in ("OPENAI_API_KEY", "XAI_API_KEY", "OPENROUTER_API_KEY", "CUSTOM_API_URL", "GOOGLE_ALLOWED_MODELS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DYNAMIC_MODEL_SELECTION", "1")

    import utils.model_restrictions

    monkeypatch.setattr(utils.model_restrictions, "_restriction_service", None)
    ModelProviderRegistry.reset_for_testing()
    try:
        ModelProviderRegistry.register_provider(ProviderType.GOOGLE, GeminiModelProvider)
        provider = ModelProviderRegistry.get_provider(ProviderType.GOOGLE)
        assert "gemini-4-carbon" in ModelProviderRegistry._get_allowed_models_for_provider(
            provider, ProviderType.GOOGLE
        )
        assert (
            ModelProviderRegistry.get_preferred_fallback_model(ToolModelCategory.EXTENDED_REASONING) == "gemini-4-neon"
        )
    finally:
        ModelProviderRegistry.reset_for_testing()


def test_november_10_releases():
    # Models released or listed 2026-10-28..11-10: AA values read 2026-11-10, scored on the high-effort ladder.
    a = _models("anthropic_models.json")
    f52 = a["claude-fable-5-2"]
    # AA v5.1.1 values (read 2026-12-27).
    assert f52["intelligence_score"] == 20 and f52["aa_index"] == 58
    assert f52["aa_index_by_effort"] == {"low": 51, "medium": 54, "high": 58, "xhigh": 59, "max": 62}
    assert "fable" in f52["aliases"] and "fable-5.2" in f52["aliases"]
    # Fable 5.2 has a higher aa_index than Opus 5.5. Since 2026-12-27 Opus 5.6 (61) has the highest aa_index of
    # every Claude model at 20, so Opus 5.6 wins the Anthropic tie-break.
    assert f52["aa_index"] > a["claude-opus-5-5"]["aa_index"]
    assert a["claude-opus-5-6"]["aa_index"] > f52["aa_index"]

    orm = _orm()
    assert "fable" in orm["anthropic/claude-fable-5.2"]["aliases"]
    expected = {
        "anthropic/claude-fable-5.2": 20,  # AA v5.1.1 58 at high
        "google/gemini-4-carbon": 20,  # AA v5.1.1 55 at high
        "meta/muse-ember": 17,  # AA v5 xhigh 34, high estimated at 32
        "tencent/hy4": 17,  # AA v5.1.1 32, one row (read 2026-12-27)
        "meta/muse-wonder": 18,  # AA v5.1.1 high 37 (read 2026-12-27)
        "z-ai/glm-5.3-flash": 14,  # AA v5.1.1 max 26, high estimated at 22 (read 2026-12-27)
        "mistralai/mistral-small-2603": 5,  # first v5 value: 4
        "google/gemma-4-31b-it": 5,  # first v5 value: 4
        "openai/gpt-oss-120b": 5,  # first v5 value: 4 at high
    }
    for name, score in expected.items():
        assert orm[name]["intelligence_score"] == score, name
        assert orm[name].get("aa_index_by_effort"), name
    assert "ESTIMATE" in orm["meta/muse-ember"]["description"]
    assert "ESTIMATE" not in orm["meta/muse-wonder"]["description"]
    # Hy4 has one AA row and no confirmed effort control; Muse Ember answered at low and max.
    assert "effort_levels" not in orm["tencent/hy4"]
    assert orm["meta/muse-ember"]["effort_levels"] == ["low", "medium", "high", "xhigh", "max"]

    # OpenRouter has no provider for Mercury 3 since 2026-11-08, so auto mode must never pick it.
    mercury = orm["inception/mercury-3"]
    assert mercury["auto_selectable"] is False
    assert "UNAVAILABLE" in mercury["description"]
