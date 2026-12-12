"""Tests for Gemini thinking levels, continuation requests and MAX_TOKENS handling (issue #58).

The responses are real google-genai response objects, built by hand, so the tests cover the SDK's own
text and usage fields. The continuation tests need google-genai 3.x (continuation tokens).
"""

import dataclasses
import logging
from unittest.mock import MagicMock

import pytest
from google.genai import types

import providers.gemini as gemini_module
from providers.gemini import GeminiModelProvider, GeminiThinkingExhaustedError

LEVEL_MODEL = "gemini-3-flash-preview"
BUDGET_MODEL = "gemini-2.5-flash"

needs_continuation = pytest.mark.skipif(
    not gemini_module._SDK_HAS_CONTINUATION, reason="google-genai without continuation tokens"
)
needs_thinking_level = pytest.mark.skipif(
    not gemini_module._SDK_HAS_THINKING_LEVEL, reason="google-genai without ThinkingConfig.thinking_level"
)


def make_response(text, finish_reason="STOP", *, thoughts=0, output=None, prompt=100, token=None, thought_text=None):
    """Build a GenerateContentResponse with one candidate."""
    parts = []
    if thought_text:
        parts.append(types.Part(text=thought_text, thought=True))
    if text:
        parts.append(types.Part(text=text))
    candidate_kwargs = {
        "content": types.Content(role="model", parts=parts or None),
        "finish_reason": getattr(types.FinishReason, finish_reason),
    }
    if token is not None:
        candidate_kwargs["continuation_token"] = token
    return types.GenerateContentResponse(
        candidates=[types.Candidate(**candidate_kwargs)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt,
            candidates_token_count=len(text or "") if output is None else output,
            thoughts_token_count=thoughts,
        ),
    )


@pytest.fixture
def provider():
    provider = GeminiModelProvider("test-key")
    provider._client = MagicMock()
    return provider


def with_effort_levels(provider, monkeypatch, levels):
    """Make the provider report effort_levels for every model, as a conf entry would."""
    original = provider.get_capabilities

    def get_capabilities(model_name):
        return dataclasses.replace(original(model_name), effort_levels=list(levels))

    monkeypatch.setattr(provider, "get_capabilities", get_capabilities)


def sent_configs(provider):
    return [call.kwargs["config"] for call in provider.client.models.generate_content.call_args_list]


class TestThinkingConfig:
    @needs_thinking_level
    @pytest.mark.parametrize(
        "thinking_mode, expected",
        [("minimal", "MINIMAL"), ("low", "LOW"), ("medium", "MEDIUM"), ("high", "HIGH"), ("max", "HIGH")],
    )
    def test_effort_levels_send_a_thinking_level(self, provider, monkeypatch, thinking_mode, expected):
        with_effort_levels(provider, monkeypatch, ["minimal", "low", "medium", "high"])
        provider.client.models.generate_content.return_value = make_response("answer")

        result = provider.generate_content("hi", LEVEL_MODEL, thinking_mode=thinking_mode)

        thinking_config = sent_configs(provider)[0].thinking_config
        assert thinking_config.thinking_level.name == expected
        assert thinking_config.thinking_budget is None
        assert result.metadata["thinking_level"] == expected
        assert result.metadata["reasoning_effort"] == ("high" if thinking_mode == "max" else thinking_mode)

    @needs_thinking_level
    def test_level_is_clamped_to_the_declared_levels(self, provider, monkeypatch):
        with_effort_levels(provider, monkeypatch, ["low", "high"])
        provider.client.models.generate_content.return_value = make_response("answer")

        provider.generate_content("hi", LEVEL_MODEL, thinking_mode="minimal")

        assert sent_configs(provider)[0].thinking_config.thinking_level.name == "LOW"

    def test_model_without_effort_levels_keeps_the_budget(self, provider):
        provider.client.models.generate_content.return_value = make_response("answer")

        result = provider.generate_content("hi", BUDGET_MODEL, thinking_mode="high")

        thinking_config = sent_configs(provider)[0].thinking_config
        max_thinking = provider.get_capabilities(BUDGET_MODEL).max_thinking_tokens
        assert thinking_config.thinking_budget == int(max_thinking * GeminiModelProvider.THINKING_BUDGETS["high"])
        assert thinking_config.thinking_level is None
        assert result.metadata["thinking_level"] is None

    @needs_continuation
    def test_sdk_automatic_continuation_is_off(self, provider):
        provider.client.models.generate_content.return_value = make_response("answer")

        provider.generate_content("hi", BUDGET_MODEL)

        assert sent_configs(provider)[0].automatic_continuation is False


class TestConfiguredLevels:
    def test_conf_levels_are_gemini_thinking_levels(self):
        for name, caps in GeminiModelProvider.get_all_model_capabilities(GeminiModelProvider("test-key")).items():
            assert set(caps.effort_levels) <= set(GeminiModelProvider.THINKING_LEVELS), name
            if caps.effort_levels:
                assert caps.supports_extended_thinking, name

    @needs_thinking_level
    @pytest.mark.parametrize(
        "thinking_mode, expected", [("minimal", "LOW"), ("low", "LOW"), ("medium", "MEDIUM"), ("max", "HIGH")]
    )
    def test_carbon_gets_a_confirmed_level(self, provider, thinking_mode, expected):
        # Issues #58 and #60: live calls confirmed LOW, MEDIUM and HIGH for Gemini 4 Carbon; MINIMAL gets HTTP 400.
        provider.client.models.generate_content.return_value = make_response("answer")

        provider.generate_content("hi", "gemini-4-carbon", thinking_mode=thinking_mode)

        assert sent_configs(provider)[0].thinking_config.thinking_level.name == expected

    def test_models_that_reject_minimal_do_not_list_it(self):
        # Issue #60: these models answer thinking_level MINIMAL with HTTP 400.
        capabilities = GeminiModelProvider.get_all_model_capabilities(GeminiModelProvider("test-key"))
        for name in ("gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.7-flash"):
            assert capabilities[name].effort_levels == ["low", "medium", "high"], name


class TestThinkingBudgetLimit:
    """The Gemini API accepts a thinking_budget of at most 65535 (issue #47)."""

    @pytest.mark.parametrize("model_name", ["gemini-4-neon", "gemini-4-hydrogen"])
    def test_max_on_an_sdk_without_thinking_levels_stays_in_the_limit(self, provider, monkeypatch, model_name):
        # An old google-genai has no ThinkingConfig.thinking_level, so these models get a budget.
        monkeypatch.setattr(gemini_module, "_SDK_HAS_THINKING_LEVEL", False)
        provider.client.models.generate_content.return_value = make_response("answer")

        provider.generate_content("hi", model_name, thinking_mode="max")

        thinking_config = sent_configs(provider)[0].thinking_config
        assert thinking_config.thinking_budget == GeminiModelProvider.MAX_THINKING_BUDGET == 65535
        assert thinking_config.thinking_level is None

    def test_budget_above_the_limit_is_clamped(self, provider, monkeypatch):
        capabilities = provider.get_all_model_capabilities()
        oversized = dict(capabilities)
        oversized[BUDGET_MODEL] = dataclasses.replace(capabilities[BUDGET_MODEL], max_thinking_tokens=100000)
        monkeypatch.setattr(provider, "get_all_model_capabilities", lambda: oversized)
        provider.client.models.generate_content.return_value = make_response("answer")

        provider.generate_content("hi", BUDGET_MODEL, thinking_mode="max")

        assert sent_configs(provider)[0].thinking_config.thinking_budget == GeminiModelProvider.MAX_THINKING_BUDGET

    def test_conf_max_thinking_tokens_are_in_the_limit(self):
        for name, caps in GeminiModelProvider.get_all_model_capabilities(GeminiModelProvider("test-key")).items():
            assert caps.max_thinking_tokens <= GeminiModelProvider.MAX_THINKING_BUDGET, name


class TestMaxTokens:
    def test_empty_answer_at_max_tokens_is_its_own_error(self, provider):
        provider.client.models.generate_content.return_value = make_response(
            None, "MAX_TOKENS", thoughts=65533, output=3, prompt=41267, thought_text="thinking..."
        )

        with pytest.raises(GeminiThinkingExhaustedError) as excinfo:
            provider.generate_content("review this", BUDGET_MODEL, thinking_mode="high")

        message = str(excinfo.value)
        assert "used its whole output limit for thinking" in message
        assert "65,533 thinking tokens" in message
        assert "lower thinking_mode" in message
        # No retry: the same request thinks as long and fails in the same way.
        assert provider.client.models.generate_content.call_count == 1

    def test_partial_answer_at_max_tokens_is_returned_with_a_warning(self, provider, caplog):
        provider.client.models.generate_content.return_value = make_response(
            "partial answer", "MAX_TOKENS", thoughts=60000
        )

        with caplog.at_level(logging.WARNING, logger="providers.gemini"):
            result = provider.generate_content("review this", BUDGET_MODEL)

        assert result.content == "partial answer"
        assert result.metadata["finish_reason"] == "MAX_TOKENS"
        assert "answer can be incomplete" in caplog.text

    def test_thought_parts_are_not_in_the_answer(self, provider):
        provider.client.models.generate_content.return_value = make_response(
            "the answer", thought_text="hidden thoughts", thoughts=500
        )

        result = provider.generate_content("hi", BUDGET_MODEL)

        assert result.content == "the answer"
        assert result.usage["thinking_tokens"] == 500


@needs_continuation
class TestContinuation:
    def test_continuation_then_final_part(self, provider, caplog):
        provider.client.models.generate_content.side_effect = [
            make_response("first half, ", "CONTINUATION", thoughts=30000, output=12, prompt=41267, token=b"tok-1"),
            make_response("second half", "STOP", thoughts=5000, output=11, prompt=41267),
        ]

        with caplog.at_level(logging.INFO, logger="providers.gemini"):
            result = provider.generate_content("review this", BUDGET_MODEL)

        assert result.content == "first half, second half"
        assert result.metadata["finish_reason"] == "STOP"
        assert result.metadata["request_count"] == 2
        assert result.usage == {
            "input_tokens": 41267,
            "output_tokens": 23,
            "thinking_tokens": 35000,
            "total_tokens": 41290,
        }

        first, second = sent_configs(provider)
        assert first.continuation_token is None
        assert second.continuation_token == b"tok-1"
        assert second.automatic_continuation is False

        assert "request 1 ended" in caplog.text
        assert "finish_reason=CONTINUATION continuation_token=yes" in caplog.text
        assert "thinking_tokens=30,000" in caplog.text
        assert "request 2 started (continuation)" in caplog.text
        assert "finish_reason=STOP continuation_token=no" in caplog.text

    def test_token_with_final_finish_reason_does_not_continue(self, provider):
        provider.client.models.generate_content.return_value = make_response("done", "STOP", token=b"stale")

        result = provider.generate_content("hi", BUDGET_MODEL)

        assert result.content == "done"
        assert provider.client.models.generate_content.call_count == 1

    def test_failed_continuation_request_is_retried_from_its_token(self, provider, monkeypatch):
        monkeypatch.setattr("time.sleep", lambda _seconds: None)
        provider.client.models.generate_content.side_effect = [
            make_response("a", "CONTINUATION", token=b"tok-1"),
            RuntimeError("503 service unavailable"),
            make_response("b", "STOP"),
        ]

        result = provider.generate_content("hi", BUDGET_MODEL)

        assert result.content == "ab"
        configs = sent_configs(provider)
        assert [c.continuation_token for c in configs] == [None, b"tok-1", b"tok-1"]

    def test_continuation_has_a_request_limit(self, provider, monkeypatch):
        monkeypatch.setattr(GeminiModelProvider, "MAX_CONTINUATION_REQUESTS", 3)
        provider.client.models.generate_content.side_effect = lambda **_kwargs: make_response(
            "x", "CONTINUATION", token=b"again"
        )

        with pytest.raises(RuntimeError, match="still asked for a continuation after 3 requests"):
            provider.generate_content("hi", BUDGET_MODEL)

        assert provider.client.models.generate_content.call_count == 3
