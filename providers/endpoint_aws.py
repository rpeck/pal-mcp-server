"""AWS transports for endpoint profiles: Amazon Bedrock (Converse) and SageMaker real-time endpoints.

Both sign requests with SigV4 through ``boto3`` and the standard AWS credential chain (environment, the named
profile, SSO, instance role). ``boto3`` is imported only when such an endpoint is used, so PAL runs without it.
The region, profile and endpoint come from the profile file; PAL never changes them or tries another region.

- Bedrock: ``Converse`` / ``ConverseStream`` with the profile's ``served_id`` as the model ID, inference
  profile ID or ARN. The Bedrock OpenAI-compatible route uses the "bedrock-openai" engine instead (HTTP client).
- SageMaker: ``InvokeEndpoint`` / ``InvokeEndpointWithResponseStream`` with an OpenAI Chat Completions JSON
  body, the contract of the Hugging Face vLLM container for SageMaker. The endpoint's container decides the
  contract; this is not a public OpenAI URL.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable
from typing import Any

from utils.image_utils import validate_image
from utils.model_calls import raise_if_cancelled

from .base import NonRetryableProviderError
from .openai_compatible import raise_if_no_answer, split_inline_thinking
from .registries.endpoints import EndpointConfig
from .shared import ModelResponse, ProviderType
from .shared.effort import effort_request_fields, resolve_reasoning_effort

logger = logging.getLogger(__name__)

# AWS error codes that a new attempt can fix.
_RETRYABLE_CODES = {
    "ThrottlingException",
    "ServiceUnavailableException",
    "InternalServerException",
    "ModelNotReadyException",
    "InternalFailure",
}
_STOP_REASONS = {"max_tokens": "length", "end_turn": "stop", "stop_sequence": "stop", "tool_use": "tool_calls"}


def _import_boto3():
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise ImportError(
            "Bedrock and SageMaker endpoints need boto3. Install it in PAL's environment with "
            "'pip install boto3'; no other route needs it."
        ) from exc
    return boto3, Config


class _AwsClientBase:
    SERVICE = ""

    def __init__(self, endpoint: EndpointConfig, client: Any = None) -> None:
        self._endpoint = endpoint
        self._client = client

    def _aws(self):
        if self._client is None:
            boto3, Config = _import_boto3()
            session = boto3.Session(profile_name=self._endpoint.profile, region_name=self._endpoint.region)
            self._client = session.client(
                self.SERVICE,
                region_name=self._endpoint.region,
                config=Config(
                    connect_timeout=self._endpoint.connect_timeout_s,
                    read_timeout=self._endpoint.idle_timeout_s,
                    retries={"max_attempts": 1, "mode": "standard"},  # PAL counts the attempts itself
                ),
            )
        return self._client

    def _with_retries(self, operation):
        attempts = max(1, self._endpoint.max_attempts)
        delays = [1, 3, 5]
        for index in range(attempts):
            raise_if_cancelled()
            try:
                return operation()
            except NonRetryableProviderError:
                raise
            except Exception as exc:  # noqa: BLE001
                response = getattr(exc, "response", None)
                code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
                if code not in _RETRYABLE_CODES or index + 1 >= attempts:
                    raise
                delay = delays[min(index, len(delays) - 1)]
                logger.warning("Endpoint '%s': %s, retrying in %ss", self._endpoint.name, code, delay)
                time.sleep(delay)
        raise RuntimeError("unreachable")  # pragma: no cover

    def _response(self, route, content, reasoning, finish_reason, usage, max_output_tokens, extra=None):
        if route.reasoning_parser == "inkling-channels":
            from .endpoints import split_inkling_channels

            content, reasoning = split_inkling_channels(content, reasoning)
        else:
            content, reasoning = split_inline_thinking(content, reasoning)
        raise_if_no_answer(content, reasoning, finish_reason, route.served_id, max_output_tokens)
        metadata = {"finish_reason": finish_reason}
        if reasoning:
            metadata["reasoning_chars"] = len(reasoning)
        metadata.update(extra or {})
        return ModelResponse(
            content=content,
            usage=usage,
            model_name=route.served_id,
            friendly_name=f"{self._endpoint.name} ({self._endpoint.engine})",
            provider=ProviderType.ENDPOINTS,
            metadata=metadata,
        )

    def close(self) -> None:
        client, self._client = self._client, None
        close = getattr(client, "close", None)
        if callable(close):
            close()


class BedrockConverseClient(_AwsClientBase):
    """Amazon Bedrock Converse API for one endpoint profile (one region and credential profile)."""

    SERVICE = "bedrock-runtime"

    def _request(
        self, route, capabilities, prompt, system_prompt, temperature, max_output_tokens, images, thinking_mode
    ):
        content: list[dict] = [{"text": prompt}]
        if images and capabilities.supports_images:
            for image in images:
                image_bytes, mime_type = validate_image(image)
                content.append(
                    {
                        "image": {
                            "format": mime_type.split("/")[-1].replace("jpg", "jpeg"),
                            "source": {"bytes": image_bytes},
                        }
                    }
                )
        request: dict[str, Any] = {"modelId": route.served_id, "messages": [{"role": "user", "content": content}]}
        if system_prompt:
            request["system"] = [{"text": system_prompt}]
        inference: dict[str, Any] = {}
        if max_output_tokens:
            inference["maxTokens"] = max_output_tokens
        effective = capabilities.get_effective_temperature(temperature)
        if effective is not None:
            inference["temperature"] = effective
        if inference:
            request["inferenceConfig"] = inference
        effort = resolve_reasoning_effort(thinking_mode, capabilities)
        if effort is not None:
            fields = effort_request_fields(effort, capabilities)
            if fields:
                request["additionalModelRequestFields"] = fields
        return request, effort

    def generate(self, route, capabilities, prompt, system_prompt, temperature, max_output_tokens, **kwargs):
        request, effort = self._request(
            route,
            capabilities,
            prompt,
            system_prompt,
            temperature,
            max_output_tokens,
            kwargs.get("images"),
            kwargs.get("thinking_mode"),
        )
        if self._endpoint.stream:
            return self._with_retries(lambda: self._stream(route, request, effort, max_output_tokens))
        return self._with_retries(lambda: self._once(route, request, effort, max_output_tokens))

    def _once(self, route, request, effort, max_output_tokens):
        result = self._aws().converse(**request)
        texts, reasoning = [], []
        for block in result.get("output", {}).get("message", {}).get("content", []):
            if "text" in block:
                texts.append(block["text"])
            reasoning_block = block.get("reasoningContent", {}).get("reasoningText", {})
            if reasoning_block.get("text"):
                reasoning.append(reasoning_block["text"])
        usage = _converse_usage(result.get("usage"))
        finish = _STOP_REASONS.get(result.get("stopReason"), result.get("stopReason"))
        return self._response(
            route, "".join(texts), "".join(reasoning), finish, usage, max_output_tokens, {"reasoning_effort": effort}
        )

    def _stream(self, route, request, effort, max_output_tokens):
        result = self._aws().converse_stream(**request)
        texts, reasoning, usage, stop, events = [], [], {}, None, 0
        try:
            for event in result.get("stream", []):
                raise_if_cancelled()
                events += 1
                for error_key in (
                    "internalServerException",
                    "modelStreamErrorException",
                    "throttlingException",
                    "validationException",
                    "serviceUnavailableException",
                ):
                    if error_key in event:
                        raise RuntimeError(f"{error_key}: {event[error_key].get('message', '')}")
                delta = event.get("contentBlockDelta", {}).get("delta", {})
                if delta.get("text"):
                    texts.append(delta["text"])
                if delta.get("reasoningContent", {}).get("text"):
                    reasoning.append(delta["reasoningContent"]["text"])
                if "messageStop" in event:
                    stop = event["messageStop"].get("stopReason")
                if "metadata" in event:
                    usage = _converse_usage(event["metadata"].get("usage"))
        except NonRetryableProviderError:
            raise
        except Exception as exc:
            if events:
                raise NonRetryableProviderError(
                    f"The Bedrock stream stopped after {events} events ({type(exc).__name__}: {exc})."
                ) from exc
            raise
        if stop is None:
            raise NonRetryableProviderError(f"The Bedrock stream ended after {events} events without a stop reason.")
        finish = _STOP_REASONS.get(stop, stop)
        return self._response(
            route,
            "".join(texts),
            "".join(reasoning),
            finish,
            usage,
            max_output_tokens,
            {"reasoning_effort": effort, "streamed": True},
        )


def _converse_usage(raw: dict | None) -> dict:
    if not raw:
        return {}
    return {
        "input_tokens": raw.get("inputTokens", 0) or 0,
        "output_tokens": raw.get("outputTokens", 0) or 0,
        "total_tokens": raw.get("totalTokens", 0) or 0,
    }


def _openai_usage(raw: dict | None) -> dict:
    if not raw:
        return {}
    return {
        "input_tokens": raw.get("prompt_tokens", 0) or 0,
        "output_tokens": raw.get("completion_tokens", 0) or 0,
        "total_tokens": raw.get("total_tokens", 0) or 0,
    }


def _message_reasoning(message: dict) -> str:
    for key in ("reasoning_content", "reasoning"):
        value = message.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def iter_sse_json(chunks: Iterable[bytes]):
    """Yield the JSON objects of a server-sent-event byte stream whose lines can split across chunks."""
    buffer = b""
    for chunk in chunks:
        buffer += chunk
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            payload = line[5:].strip()
            if payload == b"[DONE]":
                return
            if payload:
                yield json.loads(payload)
    tail = buffer.strip()
    if tail.startswith(b"data:") and tail[5:].strip() not in (b"", b"[DONE]"):
        yield json.loads(tail[5:].strip())


class SageMakerClient(_AwsClientBase):
    """SageMaker real-time endpoint whose container speaks OpenAI Chat Completions JSON (vLLM, SGLang, TGI)."""

    SERVICE = "sagemaker-runtime"

    def _body(self, route, capabilities, prompt, system_prompt, temperature, max_output_tokens, images, thinking_mode):
        user_content: Any = prompt
        if images and capabilities.supports_images:
            import base64

            parts: list[dict] = [{"type": "text", "text": prompt}]
            for image in images:
                image_bytes, mime_type = validate_image(image)
                data = base64.b64encode(image_bytes).decode()
                parts.append({"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{data}"}})
            user_content = parts
        messages = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [
            {"role": "user", "content": user_content}
        ]
        body: dict[str, Any] = {"model": route.served_id, "messages": messages}
        if max_output_tokens:
            body["max_tokens"] = max_output_tokens
        effective = capabilities.get_effective_temperature(temperature)
        if effective is not None:
            body["temperature"] = effective
        effort = resolve_reasoning_effort(thinking_mode, capabilities)
        if effort is not None:
            body.update(effort_request_fields(effort, capabilities))
        return body, effort

    def _invoke_kwargs(self, body: dict) -> dict:
        kwargs = {
            "EndpointName": self._endpoint.endpoint_name,
            "ContentType": "application/json",
            "Accept": "application/json",
            "Body": json.dumps(body).encode(),
        }
        if self._endpoint.inference_component:
            kwargs["InferenceComponentName"] = self._endpoint.inference_component
        if self._endpoint.target_variant:
            kwargs["TargetVariant"] = self._endpoint.target_variant
        return kwargs

    def generate(self, route, capabilities, prompt, system_prompt, temperature, max_output_tokens, **kwargs):
        body, effort = self._body(
            route,
            capabilities,
            prompt,
            system_prompt,
            temperature,
            max_output_tokens,
            kwargs.get("images"),
            kwargs.get("thinking_mode"),
        )
        if self._endpoint.stream:
            body = dict(body, stream=True)
            if self._endpoint.stream_usage:
                body["stream_options"] = {"include_usage": True}
            return self._with_retries(lambda: self._stream(route, body, effort, max_output_tokens))
        return self._with_retries(lambda: self._once(route, body, effort, max_output_tokens))

    def _once(self, route, body, effort, max_output_tokens):
        result = self._aws().invoke_endpoint(**self._invoke_kwargs(body))
        data = json.loads(result["Body"].read())
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        return self._response(
            route,
            message.get("content"),
            _message_reasoning(message),
            choice.get("finish_reason"),
            _openai_usage(data.get("usage")),
            max_output_tokens,
            {"reasoning_effort": effort},
        )

    def _stream(self, route, body, effort, max_output_tokens):
        result = self._aws().invoke_endpoint_with_response_stream(**self._invoke_kwargs(body))
        texts, reasoning, usage, finish, chunks = [], [], {}, None, 0

        def payloads():
            for event in result["Body"]:
                raise_if_cancelled()
                for error_key in ("ModelStreamError", "InternalStreamFailure"):
                    if error_key in event:
                        raise RuntimeError(f"{error_key}: {event[error_key].get('Message', '')}")
                part = event.get("PayloadPart")
                if part and part.get("Bytes"):
                    yield part["Bytes"]

        try:
            for chunk in iter_sse_json(payloads()):
                chunks += 1
                if chunk.get("usage"):
                    usage = _openai_usage(chunk["usage"])
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        texts.append(delta["content"])
                    piece = _message_reasoning(delta)
                    if piece:
                        reasoning.append(piece)
                    if choice.get("finish_reason"):
                        finish = choice["finish_reason"]
        except NonRetryableProviderError:
            raise
        except Exception as exc:
            if chunks:
                raise NonRetryableProviderError(
                    f"The SageMaker stream stopped after {chunks} chunks ({type(exc).__name__}: {exc})."
                ) from exc
            raise
        if finish is None:
            raise NonRetryableProviderError(
                f"The SageMaker stream ended after {chunks} chunks without a finish reason."
            )
        return self._response(
            route,
            "".join(texts),
            "".join(reasoning),
            finish,
            usage,
            max_output_tokens,
            {"reasoning_effort": effort, "streamed": True},
        )
