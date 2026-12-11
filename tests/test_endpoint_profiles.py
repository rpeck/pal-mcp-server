"""Endpoint profiles (issue #67, with the Azure #65 and AWS #66 routes): config validation, exact model IDs,
endpoint isolation, credentials, request shaping, streaming, failures, and no fallback to another route.

Every test is offline: HTTP endpoints use httpx.MockTransport, AWS endpoints use fake boto3 clients.
"""

import json

import httpx
import pytest

from providers.endpoints import EndpointProfilesProvider
from providers.registries.endpoints import EndpointConfigError, EndpointProfileRegistry
from providers.shared import ProviderType


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    import providers.base
    import providers.endpoint_aws

    monkeypatch.setattr(providers.base.time, "sleep", lambda s: None)
    monkeypatch.setattr(providers.endpoint_aws.time, "sleep", lambda s: None)


def _model(served_id, **extra):
    entry = {"served_id": served_id, "context_window": 65536, "max_output_tokens": 8192}
    entry.update(extra)
    return entry


def _registry(*endpoints):
    return EndpointProfileRegistry(data={"endpoints": list(endpoints)})


def _completion(content="pong", reasoning=None, finish="stop", model="m"):
    message = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    return {
        "id": "c1",
        "object": "chat.completion",
        "created": 1,
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12},
    }


def _sse(chunks, done=True):
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks)
    if done:
        body += "data: [DONE]\n\n"
    return body.encode()


def _chunk(content=None, reasoning=None, finish=None, usage=None):
    delta = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    chunk = {
        "id": "s1",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "m",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    if usage is not None:
        chunk["choices"] = []
        chunk["usage"] = usage
    return chunk


class Recorder:
    """An httpx MockTransport handler that records every request and answers from a list."""

    def __init__(self, *responses):
        self.requests = []
        self.responses = list(responses)

    def __call__(self, request: httpx.Request):
        self.requests.append(request)
        response = self.responses[min(len(self.requests), len(self.responses)) - 1]
        if isinstance(response, Exception):
            raise response
        return response

    def body(self, index=-1):
        return json.loads(self.requests[index].content)


def _provider_with(transports, *endpoints):
    """EndpointProfilesProvider whose endpoint clients use the given MockTransport per endpoint name."""
    provider = EndpointProfilesProvider(registry=_registry(*endpoints))
    for name, handler in transports.items():
        client = provider._client_for(provider.registry.endpoints[name])
        client._test_transport = httpx.MockTransport(handler)
    return provider


def _json_response(data):
    return httpx.Response(200, json=data)


def _stream_response(chunks, done=True):
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_sse(chunks, done))


# --------------------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------------------


def test_names_ids_and_route_identity_stay_separate():
    registry = _registry(
        {
            "name": "mac-ollama",
            "engine": "ollama",
            "base_url": "http://127.0.0.1:11434/v1/",
            "models": [_model("qwen4:35b-a3b-q8_0", family="qwen4-35b-a3b", quantization="Q8_0")],
        },
        {
            "name": "lan-splash",
            "engine": "splash",
            "base_url": "http://192.168.1.50:8090/v1",
            "models": [_model("local/Inkling-2-Mini", aliases=["ink-lan"])],
        },
    )
    caps = registry.resolve("mac-ollama/qwen4:35b-a3b-q8_0")
    assert caps.model_name == "mac-ollama/qwen4:35b-a3b-q8_0"
    assert caps.provider == ProviderType.ENDPOINTS
    assert caps.auto_selectable is False  # private models join auto mode only on request
    route = registry.route("MAC-OLLAMA/qwen4:35b-a3b-q8_0")  # PAL names resolve case-insensitively
    assert route.served_id == "qwen4:35b-a3b-q8_0"  # ...but the served ID keeps its exact spelling
    assert (route.family, route.quantization, route.endpoint) == ("qwen4-35b-a3b", "Q8_0", "mac-ollama")
    assert registry.route("ink-lan").served_id == "local/Inkling-2-Mini"
    assert registry.endpoints["mac-ollama"].base_url == "http://127.0.0.1:11434/v1"
    assert registry.endpoints["lan-splash"].base_url == "http://192.168.1.50:8090/v1"
    assert caps.input_price_per_m is None and caps.output_price_per_m is None  # no invented local price


@pytest.mark.parametrize(
    "endpoint, message",
    [
        ({"name": "x", "engine": "nope", "base_url": "http://h/v1", "models": [_model("m")]}, "'engine'"),
        ({"name": "x", "engine": "ollama", "models": [_model("m")]}, "'base_url'"),
        ({"name": "x", "engine": "ollama", "base_url": "http://h/v1", "models": []}, "'models'"),
        (
            {
                "name": "x",
                "engine": "ollama",
                "base_url": "http://h/v1",
                "headers": {"Authorization": "Bearer s"},
                "models": [_model("m")],
            },
            "put credentials in 'auth'",
        ),
        (
            {
                "name": "x",
                "engine": "ollama",
                "base_url": "http://h/v1",
                "auth": {"type": "bearer", "env": "sk-abc"},
                "models": [_model("m")],
            },
            "environment variable",
        ),
        ({"name": "qwen", "engine": "ollama", "base_url": "http://h/v1", "models": [_model("m")]}, "vendor prefix"),
        (
            {"name": "x", "engine": "ollama", "base_url": "http://h/v1", "models": [{"served_id": "m"}]},
            "context_window",
        ),
        (
            {"name": "x", "engine": "ollama", "base_url": "http://h/v1", "typo": 1, "models": [_model("m")]},
            "unknown keys",
        ),
        ({"name": "x", "engine": "bedrock", "models": [_model("m")]}, "'region'"),
        ({"name": "x", "engine": "sagemaker", "region": "us-east-1", "models": [_model("m")]}, "'endpoint_name'"),
        (
            {
                "name": "x",
                "engine": "ollama",
                "base_url": "http://h/v1",
                "models": [_model("m"), _model("m", model_name="x/other")],
            },
            "served_id twice",
        ),
    ],
)
def test_invalid_profiles_name_the_endpoint_and_field(endpoint, message):
    with pytest.raises(EndpointConfigError, match=message):
        _registry(endpoint)


def test_duplicate_alias_across_endpoints_is_an_error():
    a = {"name": "a", "engine": "ollama", "base_url": "http://h1/v1", "models": [_model("m", aliases=["same"])]}
    b = {"name": "b", "engine": "lmstudio", "base_url": "http://h2/v1", "models": [_model("m", aliases=["same"])]}
    with pytest.raises(EndpointConfigError, match="alias 'same'"):
        _registry(a, b)


def test_registry_reads_the_file_named_by_the_environment(tmp_path, monkeypatch):
    path = tmp_path / "endpoints.json"
    path.write_text(
        json.dumps(
            {
                "endpoints": [
                    {
                        "name": "box",
                        "engine": "llamacpp",
                        "base_url": "http://h:8081/v1",
                        "models": [_model("Qwen4-35B-A3B-UD-Q4_K_M")],
                    }
                ]
            }
        )
    )
    monkeypatch.setenv("ENDPOINTS_CONFIG_PATH", str(path))
    assert EndpointProfileRegistry().list_models() == ["box/Qwen4-35B-A3B-UD-Q4_K_M"]


# --------------------------------------------------------------------------------------------------
# Requests: exact IDs, endpoint isolation, credentials
# --------------------------------------------------------------------------------------------------


def _two_endpoints():
    loopback = {
        "name": "mac",
        "engine": "llamacpp",
        "base_url": "http://127.0.0.1:8081/v1",
        "stream": False,
        "auth": {"type": "bearer", "env": "MAC_KEY"},
        "models": [_model("Qwen4-35B-A3B:UD-Q4_K_M")],
    }
    lan = {
        "name": "lan",
        "engine": "ollama",
        "base_url": "http://192.168.7.20:11434/v1",
        "stream": False,
        "models": [_model("inkling-2-mini:26b-a5b")],
    }
    return loopback, lan


def test_each_model_goes_to_its_own_endpoint_with_its_exact_id_and_credential(monkeypatch):
    monkeypatch.setenv("MAC_KEY", "secret-mac")
    mac, lan = Recorder(_json_response(_completion())), Recorder(_json_response(_completion()))
    provider = _provider_with({"mac": mac, "lan": lan}, *_two_endpoints())

    provider.generate_content("hi", "mac/Qwen4-35B-A3B:UD-Q4_K_M")
    provider.generate_content("hi", "lan/inkling-2-mini:26b-a5b")

    assert str(mac.requests[0].url) == "http://127.0.0.1:8081/v1/chat/completions"
    assert mac.body()["model"] == "Qwen4-35B-A3B:UD-Q4_K_M"  # colon tag and case kept
    assert mac.requests[0].headers["authorization"] == "Bearer secret-mac"
    assert str(lan.requests[0].url) == "http://192.168.7.20:11434/v1/chat/completions"  # host and port kept
    assert lan.body()["model"] == "inkling-2-mini:26b-a5b"
    assert "authorization" not in lan.requests[0].headers  # no credential leaks to the other endpoint


def test_api_key_header_auth_replaces_the_bearer_header(monkeypatch):
    monkeypatch.setenv("FOUNDRY_KEY", "foundry-secret")
    handler = Recorder(_json_response(_completion()))
    endpoint = {
        "name": "foundry",
        "engine": "azure-foundry",
        "base_url": "https://res.openai.azure.com/openai/v1",
        "stream": False,
        "auth": {"type": "api-key", "env": "FOUNDRY_KEY"},
        "models": [_model("my-deployment")],
    }
    provider = _provider_with({"foundry": handler}, endpoint)
    provider.generate_content("hi", "foundry/my-deployment")
    headers = handler.requests[0].headers
    assert headers["api-key"] == "foundry-secret"
    assert "authorization" not in headers
    assert str(handler.requests[0].url) == "https://res.openai.azure.com/openai/v1/chat/completions"


def test_azure_ml_entra_token_and_deployment_header(monkeypatch):
    import providers.azure_entra

    scopes = []

    def fake_token_provider(*, label, endpoint, scope):
        scopes.append(scope)
        return lambda: "entra-token"

    monkeypatch.setattr(providers.azure_entra, "build_entra_token_provider", fake_token_provider)
    handler = Recorder(_json_response(_completion()))
    endpoint = {
        "name": "aml",
        "engine": "azure-ml",
        "base_url": "https://qwen4.eastus.inference.ml.azure.com/v1",
        "stream": False,
        "auth": {"type": "entra", "scope": "https://ml.azure.com/.default"},
        "headers": {"azureml-model-deployment": "blue"},
        "models": [_model("Qwen/Qwen4-35B-A3B-FP8")],
    }
    provider = _provider_with({"aml": handler}, endpoint)
    provider.generate_content("hi", "aml/Qwen/Qwen4-35B-A3B-FP8")
    request = handler.requests[0]
    assert request.headers["authorization"] == "Bearer entra-token"
    assert request.headers["azureml-model-deployment"] == "blue"
    assert scopes == ["https://ml.azure.com/.default"]
    assert handler.body()["model"] == "Qwen/Qwen4-35B-A3B-FP8"


def test_missing_secret_names_the_variable_and_sends_nothing(monkeypatch):
    monkeypatch.delenv("MAC_KEY", raising=False)
    handler = Recorder(_json_response(_completion()))
    provider = _provider_with({"mac": handler}, _two_endpoints()[0])
    with pytest.raises(RuntimeError, match="MAC_KEY") as info:
        provider.generate_content("hi", "mac/Qwen4-35B-A3B:UD-Q4_K_M")
    assert handler.requests == []
    assert "127.0.0.1" not in str(info.value)


# --------------------------------------------------------------------------------------------------
# Request shaping: effort, thinking off, inline reasoning
# --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra, thinking_mode, expected",
    [
        ({"effort_levels": ["none", "low", "high", "xhigh"]}, "max", {"reasoning_effort": "xhigh"}),
        (
            {"effort_levels": ["none", "low", "high"], "effort_wire_values": {"none": "off"}},
            "none",
            {"reasoning_effort": "off"},
        ),
        (
            {"effort_levels": ["low", "high"], "effort_param": "chat_template_kwargs.reasoning_effort"},
            "high",
            {"chat_template_kwargs": {"reasoning_effort": "high"}},
        ),
        (
            {"effort_levels": ["none", "high"], "thinking_off_params": {"enable_thinking": False}},
            "none",
            {"enable_thinking": False},
        ),
        ({"effort_levels": ["low", "high"], "effort_param": ""}, "high", {}),
        ({}, "high", {}),
    ],
)
def test_effort_reaches_the_field_the_route_declares(extra, thinking_mode, expected):
    handler = Recorder(_json_response(_completion()))
    endpoint = {
        "name": "e",
        "engine": "vllm",
        "base_url": "http://h:8000/v1",
        "stream": False,
        "models": [_model("m", **extra)],
    }
    provider = _provider_with({"e": handler}, endpoint)
    provider.generate_content("hi", "e/m", thinking_mode=thinking_mode)
    body = handler.body()
    sent = {k: body[k] for k in ("reasoning_effort", "chat_template_kwargs", "enable_thinking") if k in body}
    assert sent == expected


def test_inline_think_block_is_moved_out_of_the_answer():
    handler = Recorder(_json_response(_completion(content="<think>step one</think>\n\npong")))
    endpoint = {"name": "e", "engine": "ollama", "base_url": "http://h/v1", "stream": False, "models": [_model("m")]}
    response = _provider_with({"e": handler}, endpoint).generate_content("hi", "e/m")
    assert response.content == "pong"
    assert response.metadata["reasoning_chars"] == len("step one")
    assert response.metadata["endpoint"] == "e" and response.metadata["served_id"] == "m"


def test_answer_cut_by_the_output_limit_fails_once_with_a_reason():
    handler = Recorder(_json_response(_completion(content="", reasoning="x" * 40, finish="length")))
    endpoint = {
        "name": "e",
        "engine": "llamacpp",
        "base_url": "http://h/v1",
        "stream": False,
        "max_attempts": 3,
        "models": [_model("m")],
    }
    with pytest.raises(RuntimeError, match="before it wrote an answer"):
        _provider_with({"e": handler}, endpoint).generate_content("hi", "e/m", max_output_tokens=64)
    assert len(handler.requests) == 1  # not retried: the same budget gives the same result


# --------------------------------------------------------------------------------------------------
# Streaming
# --------------------------------------------------------------------------------------------------


def _stream_endpoint(**extra):
    endpoint = {"name": "s", "engine": "splash", "base_url": "http://h:8090/v1", "models": [_model("local/q4")]}
    endpoint.update(extra)
    return endpoint


def test_stream_joins_answer_and_reasoning_and_usage():
    handler = Recorder(
        _stream_response(
            [
                _chunk(reasoning="think "),
                _chunk(reasoning="more"),
                _chunk(content="po"),
                _chunk(content="ng", finish="stop"),
                _chunk(usage={"prompt_tokens": 3, "completion_tokens": 9, "total_tokens": 12}),
            ]
        )
    )
    response = _provider_with({"s": handler}, _stream_endpoint()).generate_content("hi", "s/local/q4")
    assert response.content == "pong"
    assert response.metadata["reasoning_chars"] == len("think more")
    assert response.metadata["streamed"] is True
    assert response.usage == {"input_tokens": 3, "output_tokens": 9, "total_tokens": 12}
    body = handler.body()
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
    assert body["model"] == "local/q4"


def test_stream_usage_option_can_be_turned_off():
    handler = Recorder(_stream_response([_chunk(content="pong", finish="stop")]))
    _provider_with({"s": handler}, _stream_endpoint(stream_usage=False)).generate_content("hi", "s/local/q4")
    assert "stream_options" not in handler.body()


def test_stream_that_ends_without_finish_reason_fails_without_retry():
    handler = Recorder(_stream_response([_chunk(content="partial")], done=False))
    provider = _provider_with({"s": handler}, _stream_endpoint(max_attempts=3))
    with pytest.raises(RuntimeError, match="without a finish reason") as info:
        provider.generate_content("hi", "s/local/q4")
    assert len(handler.requests) == 1
    assert "did not send the request to any other endpoint" in str(info.value)


def test_stream_dropped_after_output_is_not_retried():
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield _sse([_chunk(content="par")], done=False)
            raise httpx.RemoteProtocolError("peer closed connection")

    handler = Recorder(httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Broken()))
    with pytest.raises(RuntimeError, match="stopped after 1 chunks"):
        _provider_with({"s": handler}, _stream_endpoint(max_attempts=3)).generate_content("hi", "s/local/q4")
    assert len(handler.requests) == 1


# --------------------------------------------------------------------------------------------------
# Failures: bounded, actionable, no other route
# --------------------------------------------------------------------------------------------------


def test_unreachable_endpoint_is_tried_max_attempts_and_named_without_its_address():
    handler = Recorder(httpx.ConnectError("Connection refused"))
    endpoint = {
        "name": "lan-box",
        "engine": "omlx",
        "base_url": "http://10.1.2.3:8000/v1",
        "max_attempts": 2,
        "models": [_model("Qwen4-35B-A3B-4bit")],
    }
    with pytest.raises(RuntimeError) as info:
        _provider_with({"lan-box": handler}, endpoint).generate_content("hi", "lan-box/Qwen4-35B-A3B-4bit")
    message = str(info.value)
    assert "Endpoint 'lan-box' (omlx)" in message and "cannot connect" in message
    assert "10.1.2.3" not in message
    assert len(handler.requests) == 2


@pytest.mark.parametrize(
    "status, phrase",
    [
        (401, "refused the credential"),
        (404, "does not serve this model"),
        (400, "rejected the request"),
        (429, "rate-limiting"),
        (503, "server failed"),
    ],
)
def test_http_errors_become_one_actionable_sentence(status, phrase):
    handler = Recorder(httpx.Response(status, json={"error": {"message": "nope"}}))
    endpoint = {
        "name": "e",
        "engine": "lmstudio",
        "base_url": "http://h/v1",
        "stream": False,
        "max_attempts": 1,
        "models": [_model("m")],
    }
    with pytest.raises(RuntimeError, match=phrase):
        _provider_with({"e": handler}, endpoint).generate_content("hi", "e/m")


def test_endpoint_names_never_fall_through_to_openrouter(tmp_path, monkeypatch):
    from providers.openrouter import OpenRouterProvider

    path = tmp_path / "endpoints.json"
    path.write_text(
        json.dumps(
            {
                "endpoints": [
                    {
                        "name": "homelab",
                        "engine": "ollama",
                        "base_url": "http://h/v1",
                        "models": [_model("qwen4:35b-a3b")],
                    }
                ]
            }
        )
    )
    monkeypatch.setenv("ENDPOINTS_CONFIG_PATH", str(path))
    provider = OpenRouterProvider("test-key")
    assert provider.validate_model_name("homelab/qwen4:35b-a3b") is False
    assert provider.validate_model_name("homelab/anything-else") is False  # even a name the profile does not list
    assert provider.validate_model_name("thinkingmachines/Inkling-2-Small:peft:262144:serving;tinker://x/y") is False
    assert provider.validate_model_name("vendor/unknown-model") is True  # the generic catch-all is unchanged


def test_server_registers_endpoint_profiles_and_survives_a_broken_file(tmp_path, monkeypatch):
    import server
    from providers.registry import ModelProviderRegistry

    ModelProviderRegistry.reset_for_testing()
    path = tmp_path / "endpoints.json"
    path.write_text(
        json.dumps(
            {
                "endpoints": [
                    {"name": "box", "engine": "ollama", "base_url": "http://h/v1", "models": [_model("qwen4:35b-a3b")]}
                ]
            }
        )
    )
    monkeypatch.setenv("ENDPOINTS_CONFIG_PATH", str(path))
    monkeypatch.setenv("GEMINI_API_KEY", "sentinel")
    try:
        server.configure_providers()
        assert ProviderType.ENDPOINTS in ModelProviderRegistry.get_available_providers()
        provider = ModelProviderRegistry.get_provider_for_model("box/qwen4:35b-a3b")
        assert provider.get_provider_type() == ProviderType.ENDPOINTS

        ModelProviderRegistry.reset_for_testing()
        path.write_text("{not json")
        server.configure_providers()
        assert ProviderType.ENDPOINTS not in ModelProviderRegistry.get_available_providers()
        assert ProviderType.GOOGLE in ModelProviderRegistry.get_available_providers()
    finally:
        ModelProviderRegistry.reset_for_testing()


def test_restrictions_use_pal_names(monkeypatch):
    import utils.model_restrictions

    monkeypatch.setenv("ENDPOINTS_ALLOWED_MODELS", "mac/Qwen4-35B-A3B:UD-Q4_K_M")
    monkeypatch.setattr(utils.model_restrictions, "_restriction_service", None)
    provider = EndpointProfilesProvider(registry=_registry(*_two_endpoints()))
    assert provider.validate_model_name("mac/Qwen4-35B-A3B:UD-Q4_K_M") is True
    assert provider.validate_model_name("lan/inkling-2-mini:26b-a5b") is False


# --------------------------------------------------------------------------------------------------
# AWS: Bedrock Converse and SageMaker (fake boto3 clients)
# --------------------------------------------------------------------------------------------------


class ClientError(Exception):
    def __init__(self, code, message="error"):
        super().__init__(f"{code}: {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


class FakeBedrock:
    def __init__(self, *outcomes):
        self.calls = []
        self.outcomes = list(outcomes)

    def _next(self, name, kwargs):
        self.calls.append((name, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def converse(self, **kwargs):
        return self._next("converse", kwargs)

    def converse_stream(self, **kwargs):
        return self._next("converse_stream", kwargs)


def _aws_provider(endpoint, fake):
    provider = EndpointProfilesProvider(registry=_registry(endpoint))
    client = provider._client_for(provider.registry.endpoints[endpoint["name"]])
    client._client = fake
    return provider


_BEDROCK = {
    "name": "bedrock-use1",
    "engine": "bedrock",
    "region": "us-east-1",
    "stream": False,
    "max_attempts": 3,
    "models": [
        _model("qwen.qwen3-next-80b-a3b", effort_levels=["low", "high"], effort_param="reasoning_config.effort")
    ],
}


def test_bedrock_converse_request_and_answer():
    fake = FakeBedrock(
        ClientError("ThrottlingException"),
        {
            "output": {
                "message": {"content": [{"reasoningContent": {"reasoningText": {"text": "hmm"}}}, {"text": "pong"}]}
            },
            "stopReason": "end_turn",
            "usage": {"inputTokens": 4, "outputTokens": 6, "totalTokens": 10},
        },
    )
    response = _aws_provider(_BEDROCK, fake).generate_content(
        "hi",
        "bedrock-use1/qwen.qwen3-next-80b-a3b",
        system_prompt="be brief",
        max_output_tokens=256,
        thinking_mode="high",
    )
    assert response.content == "pong" and response.metadata["reasoning_chars"] == 3
    assert response.usage == {"input_tokens": 4, "output_tokens": 6, "total_tokens": 10}
    assert len(fake.calls) == 2  # throttled once, then answered
    request = fake.calls[-1][1]
    assert request["modelId"] == "qwen.qwen3-next-80b-a3b"
    assert request["system"] == [{"text": "be brief"}]
    assert request["inferenceConfig"]["maxTokens"] == 256
    assert request["additionalModelRequestFields"] == {"reasoning_config": {"effort": "high"}}


def test_bedrock_access_denied_is_not_retried_and_is_explained():
    fake = FakeBedrock(ClientError("AccessDeniedException", "no access"))
    with pytest.raises(RuntimeError, match="AWS refused the credentials"):
        _aws_provider(_BEDROCK, fake).generate_content("hi", "bedrock-use1/qwen.qwen3-next-80b-a3b")
    assert len(fake.calls) == 1


def test_bedrock_stream_events():
    endpoint = dict(_BEDROCK, stream=True)
    fake = FakeBedrock(
        {
            "stream": [
                {"messageStart": {"role": "assistant"}},
                {"contentBlockDelta": {"delta": {"reasoningContent": {"text": "r"}}}},
                {"contentBlockDelta": {"delta": {"text": "po"}}},
                {"contentBlockDelta": {"delta": {"text": "ng"}}},
                {"messageStop": {"stopReason": "max_tokens"}},
                {"metadata": {"usage": {"inputTokens": 1, "outputTokens": 2, "totalTokens": 3}}},
            ]
        }
    )
    response = _aws_provider(endpoint, fake).generate_content("hi", "bedrock-use1/qwen.qwen3-next-80b-a3b")
    assert response.content == "pong"
    assert response.metadata["finish_reason"] == "length"
    assert fake.calls[0][0] == "converse_stream"


class _Body:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data


class FakeSageMaker:
    def __init__(self, response=None, stream_events=None):
        self.calls = []
        self.response = response
        self.stream_events = stream_events

    def invoke_endpoint(self, **kwargs):
        self.calls.append(kwargs)
        return {"Body": _Body(json.dumps(self.response).encode())}

    def invoke_endpoint_with_response_stream(self, **kwargs):
        self.calls.append(kwargs)
        return {"Body": iter(self.stream_events)}


_SAGEMAKER = {
    "name": "sm-qwen4",
    "engine": "sagemaker",
    "region": "us-east-1",
    "endpoint_name": "qwen4-35b-fp8",
    "inference_component": "qwen4-ic",
    "stream": False,
    "models": [
        _model(
            "Qwen/Qwen4-35B-A3B-FP8",
            effort_levels=["none", "low", "high", "xhigh"],
            effort_param="chat_template_kwargs.reasoning_effort",
            effort_wire_values={"none": "off"},
        )
    ],
}


def test_sagemaker_invoke_body_and_answer():
    fake = FakeSageMaker(response=_completion(content="pong", reasoning="rr"))
    response = _aws_provider(_SAGEMAKER, fake).generate_content(
        "hi", "sm-qwen4/Qwen/Qwen4-35B-A3B-FP8", thinking_mode="none", max_output_tokens=99
    )
    assert response.content == "pong" and response.metadata["reasoning_chars"] == 2
    call = fake.calls[0]
    assert call["EndpointName"] == "qwen4-35b-fp8" and call["InferenceComponentName"] == "qwen4-ic"
    body = json.loads(call["Body"])
    assert body["model"] == "Qwen/Qwen4-35B-A3B-FP8"
    assert body["chat_template_kwargs"] == {"reasoning_effort": "off"}
    assert body["max_tokens"] == 99


def test_sagemaker_stream_lines_split_across_payload_parts():
    raw = _sse([_chunk(reasoning="r"), _chunk(content="po"), _chunk(content="ng", finish="stop")])
    parts = [{"PayloadPart": {"Bytes": raw[i : i + 37]}} for i in range(0, len(raw), 37)]
    fake = FakeSageMaker(stream_events=parts)
    response = _aws_provider(dict(_SAGEMAKER, stream=True), fake).generate_content(
        "hi", "sm-qwen4/Qwen/Qwen4-35B-A3B-FP8"
    )
    assert response.content == "pong"
    assert json.loads(fake.calls[0]["Body"])["stream"] is True


def test_sagemaker_stream_error_event_after_output_is_not_retried():
    raw = _sse([_chunk(content="po")], done=False)
    events = [{"PayloadPart": {"Bytes": raw}}, {"ModelStreamError": {"Message": "boom"}}]
    fake = FakeSageMaker(stream_events=events)
    with pytest.raises(RuntimeError, match="SageMaker stream stopped"):
        _aws_provider(dict(_SAGEMAKER, stream=True, max_attempts=3), fake).generate_content(
            "hi", "sm-qwen4/Qwen/Qwen4-35B-A3B-FP8"
        )
    assert len(fake.calls) == 1
