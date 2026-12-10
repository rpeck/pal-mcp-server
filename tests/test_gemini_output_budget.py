"""Tests for the Gemini output_token_budget (issue #58).

Gemini 4 Carbon at thinking level HIGH stopped at the API default total of 65,536 output tokens on a long
review, and finished when the request set max_output_tokens=262144. Carbon, Neon and Hydrogen accepted
every value up to 1048576, the highest value tested. A model's output_token_budget is the max_output_tokens
value that PAL sends when the tool gives none.
"""

import dataclasses
from unittest.mock import MagicMock

import pytest
from google.genai import types

import providers.gemini as gemini_module
from providers.gemini import GeminiModelProvider

needs_continuation = pytest.mark.skipif(
    not gemini_module._SDK_HAS_CONTINUATION, reason="google-genai without continuation tokens"
)


def make_response(text, finish_reason="STOP", token=None):
    candidate_kwargs = {
        "content": types.Content(role="model", parts=[types.Part(text=text)]),
        "finish_reason": getattr(types.FinishReason, finish_reason),
    }
    if token is not None:
        candidate_kwargs["continuation_token"] = token
    return types.GenerateContentResponse(
        candidates=[types.Candidate(**candidate_kwargs)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=10, candidates_token_count=5),
    )


@pytest.fixture
def provider():
    provider = GeminiModelProvider("test-key")
    provider._client = MagicMock()
    provider.client.models.generate_content.return_value = make_response("answer")
    return provider


def sent_configs(provider):
    return [call.kwargs["config"] for call in provider.client.models.generate_content.call_args_list]


@pytest.mark.parametrize(
    "model_name, max_output_tokens",
    [("gemini-4-carbon", 32768), ("gemini-4-neon", 65536), ("gemini-4-hydrogen", 65536)],
)
def test_gemini_4_models_have_the_highest_accepted_budget(model_name, max_output_tokens):
    # Issue #58: the API accepted every value up to 1048576, the highest value tested, for these models.
    capabilities = GeminiModelProvider("test-key").get_capabilities(model_name)
    assert capabilities.output_token_budget == 1048576
    # The catalog limit, which sets the ranking, does not change.
    assert capabilities.max_output_tokens == max_output_tokens


@pytest.mark.parametrize("model_name", ["gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen"])
@pytest.mark.parametrize("thinking_mode", ["medium", "high", "max"])
def test_gemini_4_models_send_their_budget(provider, model_name, thinking_mode):
    provider.generate_content("review this", model_name, thinking_mode=thinking_mode)

    assert sent_configs(provider)[0].max_output_tokens == 1048576


def test_caller_value_wins_over_the_budget(provider):
    provider.generate_content("review this", "gemini-4-carbon", max_output_tokens=4096)

    assert sent_configs(provider)[0].max_output_tokens == 4096


def test_model_without_budget_sends_no_max_output_tokens(provider):
    assert provider.get_capabilities("gemini-3.8-flash").output_token_budget == 0

    provider.generate_content("hi", "gemini-3.8-flash")

    assert sent_configs(provider)[0].max_output_tokens is None


def test_budget_from_capabilities(provider, monkeypatch):
    original = provider.get_capabilities
    monkeypatch.setattr(
        provider,
        "get_capabilities",
        lambda name: dataclasses.replace(original(name), output_token_budget=131072),
    )

    provider.generate_content("hi", "gemini-2.5-flash")

    assert sent_configs(provider)[0].max_output_tokens == 131072


@needs_continuation
def test_continuation_request_keeps_the_budget(provider):
    # The live run in #58: request 1 ended with CONTINUATION, and request 2 ended with STOP and still carried
    # a continuation token. PAL must send the budget in both requests, and stop after the STOP.
    provider.client.models.generate_content.side_effect = [
        make_response("part 1. ", "CONTINUATION", token=b"tok-1"),
        make_response("part 2.", "STOP", token=b"tok-2"),
    ]

    result = provider.generate_content("review this", "gemini-4-carbon", thinking_mode="high")

    first, second = sent_configs(provider)
    assert first.max_output_tokens == second.max_output_tokens == 1048576
    assert second.continuation_token == b"tok-1"
    assert provider.client.models.generate_content.call_count == 2
    assert result.content == "part 1. part 2."
