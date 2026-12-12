"""Endpoint-profile provider: call named model servers directly, one client per endpoint.

The profiles come from ``ENDPOINTS_CONFIG_PATH`` (see providers/registries/endpoints.py and
docs/endpoint_profiles.md). This provider covers:

- local and LAN engines with an OpenAI-compatible API: Ollama, LM Studio, llama.cpp, MLX (mlx_lm / mlx_vlm
  servers), oMLX, Splash, vLLM, SGLang;
- customer-deployed or managed cloud endpoints: Azure AI Foundry (OpenAI v1 route), Azure Machine Learning
  online endpoints, Amazon Bedrock (Converse, or its OpenAI-compatible route) and SageMaker endpoints.

Rules that hold for every route:

- A model name maps to exactly one endpoint. A failed call reports the endpoint and the cause; PAL never
  sends the request to another endpoint, region, account or provider.
- The served model ID goes to the server exactly as written in the profile.
- Each endpoint has its own client, timeouts and credential; one endpoint never sees another's secret.
- Nothing here downloads a model, starts a server, or creates cloud resources.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Any

from utils.model_calls import ModelCallCancelled

from .base import ModelProvider, NonRetryableProviderError
from .openai_compatible import OpenAICompatibleProvider, split_inline_thinking
from .registries.endpoints import EndpointConfig, EndpointModel, EndpointProfileRegistry
from .shared import ModelCapabilities, ModelResponse, ProviderType

logger = logging.getLogger(__name__)

_INKLING_THINKING_RE = re.compile(r"<\|content_thinking\|>(.*?)(?:<\|end_message\|>|$)", re.DOTALL)
_INKLING_TEXT_RE = re.compile(r"<\|content_text\|>(.*?)(?:<\|end_message\|>|$)", re.DOTALL)


def split_inkling_channels(content, reasoning: str) -> tuple:
    """Split Inkling 2's raw channel tokens into (answer, reasoning).

    A server without an Inkling reasoning parser returns, for example,
    ``<|message_model|><|content_thinking|>...<|end_message|><|message_model|><|content_text|>391<|end_message|>``.
    Text without these tokens is returned unchanged.
    """
    if not isinstance(content, str) or "<|content_" not in content:
        return content, reasoning
    thinking = "".join(match.strip() for match in _INKLING_THINKING_RE.findall(content))
    answer = "".join(_INKLING_TEXT_RE.findall(content)).strip()
    if thinking:
        reasoning = f"{reasoning}\n{thinking}".strip() if reasoning else thinking
    return answer, reasoning


class EndpointChatClient(OpenAICompatibleProvider):
    """OpenAI-compatible client for ONE endpoint. The EndpointProfilesProvider owns and calls it.

    Models are keyed by their exact served ID here. Restrictions and the cost guard are checked by the
    owning provider with PAL's model names, so this client does not check them again.
    """

    SEPARATE_INLINE_THINKING = True

    def __init__(
        self,
        endpoint: EndpointConfig,
        capabilities: dict[str, ModelCapabilities],
        parsers: dict[str, str] | None = None,
    ) -> None:
        self._endpoint = endpoint
        self._served_capabilities = capabilities
        self._parsers = parsers or {}
        self.FRIENDLY_NAME = f"{endpoint.name} ({endpoint.engine})"
        self.DEFAULT_HEADERS = dict(endpoint.headers)
        super().__init__(
            "pal-endpoint-placeholder",  # never sent: _httpx_auth removes the SDK's bearer header
            base_url=endpoint.base_url,
            connect_timeout=endpoint.connect_timeout_s,
            read_timeout=endpoint.idle_timeout_s,
            write_timeout=endpoint.idle_timeout_s,
            pool_timeout=endpoint.idle_timeout_s,
        )

    # Identity and catalog -------------------------------------------------
    def get_provider_type(self) -> ProviderType:
        return ProviderType.ENDPOINTS

    def get_all_model_capabilities(self) -> dict[str, ModelCapabilities]:
        return dict(self._served_capabilities)

    def _resolve_model_name(self, model_name: str) -> str:
        # Served IDs are exact. No case folding, no alias, no tag stripping.
        return model_name

    def _parse_allowed_models(self):
        return None

    def _ensure_model_allowed(self, capabilities, canonical_name, requested_name) -> None:
        return None

    def _authenticates_without_api_key(self) -> bool:
        return True

    # Transport ---------------------------------------------------------------
    def _configure_timeouts(self, **kwargs):
        import httpx

        # Built from the profile, without the base class log line that names the host.
        return httpx.Timeout(
            connect=kwargs["connect_timeout"],
            read=kwargs["read_timeout"],
            write=kwargs["write_timeout"],
            pool=kwargs["pool_timeout"],
        )

    def _httpx_auth(self):
        from .endpoint_auth import build_endpoint_auth

        return build_endpoint_auth(self._endpoint)

    def _max_attempts(self) -> int:
        return self._endpoint.max_attempts

    def _sdk_max_retries(self) -> int:
        # PAL counts the attempts; SDK retries would multiply the requests and the time to fail.
        return 0

    def _split_answer(self, content, reasoning: str, model_name: str | None = None):
        if self._parsers.get(model_name) == "inkling-channels":
            return split_inkling_channels(content, reasoning)
        return split_inline_thinking(content, reasoning)

    def _should_stream(self, resolved_model, capabilities) -> bool:
        return self._endpoint.stream

    def _stream_usage_supported(self) -> bool:
        return self._endpoint.stream_usage

    # Call --------------------------------------------------------------------
    def generate(
        self,
        route: EndpointModel,
        capabilities: ModelCapabilities,
        prompt: str,
        system_prompt: str | None,
        temperature: float,
        max_output_tokens: int | None,
        **kwargs: Any,
    ) -> ModelResponse:
        return self.generate_content(
            prompt=prompt,
            model_name=route.served_id,
            system_prompt=system_prompt,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            **kwargs,
        )


def _status_code(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def _aws_error_code(exc: BaseException) -> str | None:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = response.get("Error", {}).get("Code")
        return code if isinstance(code, str) else None
    return None


def _cause_chain(exc: BaseException):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def describe_endpoint_failure(endpoint: EndpointConfig, route: EndpointModel, exc: BaseException) -> str:
    """Return one actionable sentence for a failed endpoint call. It names the endpoint, never its address."""
    where = f"Endpoint '{endpoint.name}' ({endpoint.engine}) for '{route.served_id}'"
    no_switch = "PAL did not send the request to any other endpoint or provider."
    for item in _cause_chain(exc):
        name = type(item).__name__
        if isinstance(item, NonRetryableProviderError):
            return f"{where}: {item} {no_switch}"
        if name == "EndpointAuthError":
            return f"{where}: {item}"
        if name in ("ImportError", "ModuleNotFoundError") and "boto3" in str(item):
            return f"{where}: {item}"
        status = _status_code(item)
        if status in (401, 403):
            return (
                f"{where}: the server refused the credential (HTTP {status}). Check the profile's auth settings "
                f"and the secret in the variable it names. {no_switch}"
            )
        if status == 404:
            return (
                f"{where}: the server does not serve this model (HTTP 404). Compare served_id with the IDs the "
                f"server lists (GET /v1/models) and load the model on the server first. {no_switch}"
            )
        if status in (400, 422):
            detail = str(getattr(item, "message", "") or item)[:300]
            return (
                f"{where}: the server rejected the request (HTTP {status}: {detail}). A request field may not be "
                f"supported by this engine; see effort_param and thinking_off_params in the profile. {no_switch}"
            )
        if status == 429:
            return f"{where}: the server is rate-limiting requests (HTTP 429). {no_switch}"
        if status is not None and status >= 500:
            return f"{where}: the server failed (HTTP {status}). {no_switch}"
        code = _aws_error_code(item)
        if code:
            if code in ("AccessDeniedException", "UnrecognizedClientException", "ExpiredTokenException"):
                return f"{where}: AWS refused the credentials ({code}). Check the profile/region and IAM permissions. {no_switch}"
            if code in ("ResourceNotFoundException", "ValidationException", "ModelNotReadyException"):
                return f"{where}: AWS cannot run this model here ({code}: {str(item)[:300]}). {no_switch}"
            if code == "ThrottlingException":
                return f"{where}: AWS is throttling requests ({code}). {no_switch}"
            return f"{where}: AWS error {code}: {str(item)[:300]}. {no_switch}"
        if name in (
            "APITimeoutError",
            "ReadTimeout",
            "ConnectTimeout",
            "PoolTimeout",
            "ReadTimeoutError",
            "ConnectTimeoutError",
        ):
            return (
                f"{where}: no data within the timeout (connect {endpoint.connect_timeout_s:g}s, between chunks "
                f"{endpoint.idle_timeout_s:g}s). The server may be loading the model or stalled. {no_switch}"
            )
        if name in (
            "APIConnectionError",
            "ConnectError",
            "RemoteProtocolError",
            "EndpointConnectionError",
            "ConnectionError",
            "ConnectionRefusedError",
        ):
            return (
                f"{where}: PAL cannot connect. Check that the server runs, that it listens on the address in the "
                f"profile (a server for LAN clients must listen on its LAN address or 0.0.0.0, not on loopback "
                f"only), and that a firewall allows the port. {no_switch}"
            )
    return f"{where}: {type(exc).__name__}: {exc} {no_switch}"


class EndpointProfilesProvider(ModelProvider):
    """Route each configured model to its own endpoint, with no fallback between endpoints or providers."""

    FRIENDLY_NAME = "Endpoint profiles"

    def __init__(self, api_key: str = "", registry: EndpointProfileRegistry | None = None, **kwargs) -> None:
        super().__init__(api_key, **kwargs)
        self._registry = registry if registry is not None else EndpointProfileRegistry()
        self._clients: dict[str, Any] = {}
        self._lock = threading.Lock()
        logger.info(
            "Endpoint profiles: %d endpoints, %d models",
            len(self._registry.endpoints),
            len(self._registry.model_map),
        )

    # Identity and catalog -------------------------------------------------
    def get_provider_type(self) -> ProviderType:
        return ProviderType.ENDPOINTS

    @property
    def registry(self) -> EndpointProfileRegistry:
        return self._registry

    def get_all_model_capabilities(self) -> dict[str, ModelCapabilities]:
        return dict(self._registry.model_map)

    def get_model_registry(self) -> dict[str, ModelCapabilities] | None:
        return dict(self._registry.model_map)

    def _resolve_model_name(self, model_name: str) -> str:
        return self._registry.canonical_name(model_name) or model_name

    def _lookup_capabilities(self, canonical_name: str, requested_name: str | None = None):
        return self._registry.model_map.get(canonical_name)

    # Clients -------------------------------------------------------------------
    def _client_for(self, endpoint: EndpointConfig):
        with self._lock:
            client = self._clients.get(endpoint.name)
            if client is None:
                client = self._build_client(endpoint)
                self._clients[endpoint.name] = client
            return client

    def _build_client(self, endpoint: EndpointConfig):
        if endpoint.transport == "openai":
            routes = [self._registry.routes[name] for name in endpoint.model_names]
            served = {route.served_id: self._registry.model_map[route.model_name] for route in routes}
            parsers = {route.served_id: route.reasoning_parser for route in routes}
            return EndpointChatClient(endpoint, served, parsers)
        if endpoint.transport == "bedrock":
            from .endpoint_aws import BedrockConverseClient

            return BedrockConverseClient(endpoint)
        if endpoint.transport == "sagemaker":
            from .endpoint_aws import SageMakerClient

            return SageMakerClient(endpoint)
        raise ValueError(f"Endpoint '{endpoint.name}': unknown transport '{endpoint.transport}'")

    # Call ----------------------------------------------------------------------
    def generate_content(
        self,
        prompt: str,
        model_name: str,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_output_tokens: int | None = None,
        **kwargs,
    ) -> ModelResponse:
        capabilities = self.get_capabilities(model_name)  # restrictions and cost guard, with PAL names
        canonical = capabilities.model_name
        route = self._registry.routes[canonical]
        endpoint = self._registry.endpoints[route.endpoint]
        client = self._client_for(endpoint)
        try:
            response = client.generate(
                route,
                capabilities,
                prompt,
                system_prompt,
                temperature,
                max_output_tokens,
                **kwargs,
            )
        except ModelCallCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - every failure becomes one actionable message
            message = describe_endpoint_failure(endpoint, route, exc)
            logger.error(message)
            raise RuntimeError(message) from exc

        response.model_name = canonical
        response.provider = ProviderType.ENDPOINTS
        response.friendly_name = f"Endpoint {endpoint.name}"
        metadata = dict(response.metadata or {})
        metadata.update(
            {
                "endpoint": endpoint.name,
                "engine": endpoint.engine,
                "served_id": route.served_id,
                "family": route.family,
                "quantization": route.quantization,
            }
        )
        response.metadata = metadata
        return response

    def close(self) -> None:
        with self._lock:
            clients, self._clients = self._clients, {}
        for client in clients.values():
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass
