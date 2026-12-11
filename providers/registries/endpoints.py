"""Endpoint profiles: named model servers that PAL calls directly (local engines, LAN hosts, cloud endpoints).

A profile file (path in ``ENDPOINTS_CONFIG_PATH``) lists endpoints. Each endpoint has a unique name, an engine,
a transport, an address, its own authentication and the exact models that it serves::

    {
      "endpoints": [
        {
          "name": "mac-ollama",
          "engine": "ollama",
          "base_url": "http://127.0.0.1:11434/v1",
          "models": [
            {"served_id": "qwen4:35b-a3b", "family": "qwen4-35b-a3b", "quantization": "Q4_K_M",
             "context_window": 262144, "max_output_tokens": 32768}
          ]
        }
      ]
    }

PAL names each model ``<endpoint>/<served_id>`` (here ``mac-ollama/qwen4:35b-a3b``) unless the entry sets
``model_name``. The served ID goes to the server exactly as written: case, slashes, colon tags and every other
character stay. The logical family, the quantization, the endpoint and the served ID are separate fields.

The file can contain private host names, so it lives outside the repository. See docs/endpoint_profiles.md.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from utils.env import get_env

from ..shared import ModelCapabilities, ProviderType, TemperatureConstraint
from .base import CAPABILITY_FIELD_NAMES

logger = logging.getLogger(__name__)

CONFIG_ENV_VAR = "ENDPOINTS_CONFIG_PATH"

# engine -> transport. The engine names the server software; the transport is how PAL talks to it.
ENGINES: dict[str, str] = {
    # Local and LAN engines with an OpenAI-compatible /v1 API.
    "ollama": "openai",
    "lmstudio": "openai",
    "llamacpp": "openai",
    "mlx": "openai",  # mlx_lm.server or mlx_vlm.server
    "omlx": "openai",
    "splash": "openai",
    "vllm": "openai",
    "sglang": "openai",
    "openai-compatible": "openai",
    # Cloud endpoints that a customer deploys or a cloud sells.
    "azure-foundry": "openai",  # Foundry Models, OpenAI v1 route (/openai/v1)
    "azure-ml": "openai",  # Azure ML managed online endpoint with an OpenAI-compatible scoring route
    "bedrock": "bedrock",  # Amazon Bedrock Converse / ConverseStream, AWS credential chain
    "bedrock-openai": "openai",  # Amazon Bedrock OpenAI-compatible route, Bedrock API key
    "sagemaker": "sagemaker",  # SageMaker real-time endpoint, InvokeEndpoint(WithResponseStream)
}

AUTH_TYPES = {"none", "bearer", "api-key", "entra", "aws"}

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_ENV_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")

# Endpoint keys and their meaning. Every other key is an error, so a typo does not pass silently.
_ENDPOINT_KEYS = {
    "name",
    "engine",
    "base_url",
    "auth",
    "headers",
    "stream",
    "stream_usage",
    "connect_timeout_s",
    "idle_timeout_s",
    "max_attempts",
    "region",
    "profile",
    "endpoint_name",
    "inference_component",
    "target_variant",
    "description",
    "models",
}
# Model keys that are route identity, not capabilities.
_MODEL_IDENTITY_KEYS = {"served_id", "family", "quantization", "artifact", "runtime", "reasoning_parser"}

# How PAL separates the reasoning from the answer when the server leaves both in the answer text:
# "think-tags": a leading <think>...</think> block (the default); "inkling-channels": Inkling 2's
# <|content_thinking|>...<|end_message|> and <|content_text|>...<|end_message|> channels.
REASONING_PARSERS = {"think-tags", "inkling-channels"}

# Header names that carry credentials: they must come from "auth", never from the static "headers".
_SECRET_HEADERS = {"authorization", "api-key", "x-api-key", "ocp-apim-subscription-key"}


class EndpointConfigError(ValueError):
    """The endpoint profile file is not valid. The message names the endpoint and the field."""


@dataclass
class EndpointAuth:
    """How PAL authenticates to one endpoint. Secrets are read from the named environment variable only."""

    type: str = "none"
    env: str | None = None  # bearer / api-key: the environment variable that holds the secret
    header: str | None = None  # api-key: header name (default "api-key")
    scope: str | None = None  # entra: the token scope, e.g. https://ml.azure.com/.default


@dataclass
class EndpointConfig:
    """One model server: where it is, how to reach it, and which exact models it serves."""

    name: str
    engine: str
    transport: str
    base_url: str | None = None
    auth: EndpointAuth = field(default_factory=EndpointAuth)
    headers: dict[str, str] = field(default_factory=dict)
    stream: bool = True
    stream_usage: bool = True
    connect_timeout_s: float = 10.0
    idle_timeout_s: float = 300.0
    max_attempts: int = 2
    region: str | None = None
    profile: str | None = None
    endpoint_name: str | None = None
    inference_component: str | None = None
    target_variant: str | None = None
    description: str = ""
    model_names: list[str] = field(default_factory=list)


@dataclass
class EndpointModel:
    """Route identity of one served model. Capabilities live in the matching ModelCapabilities."""

    model_name: str
    endpoint: str
    served_id: str
    family: str | None = None
    quantization: str | None = None
    artifact: str | None = None
    runtime: str | None = None
    reasoning_parser: str = "think-tags"


def config_path() -> Path | None:
    """Return the configured profile file path, or None when ENDPOINTS_CONFIG_PATH is not set."""
    raw = (get_env(CONFIG_ENV_VAR) or "").strip()
    return Path(raw).expanduser() if raw else None


def configured_endpoint_names() -> set[str]:
    """Return the endpoint names in the profile file, read leniently, in lower case.

    Other providers use this to refuse a model name that starts with ``<endpoint>/``, so a local or private
    model name never goes to a hosted catch-all route, even when the profile file has an error.
    """
    path = config_path()
    if not path or not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a broken file still must not leak names; the provider reports it
        return set()
    names = set()
    for endpoint in data.get("endpoints", []) if isinstance(data, dict) else []:
        if isinstance(endpoint, dict) and isinstance(endpoint.get("name"), str):
            names.add(endpoint["name"].lower())
    return names


def is_endpoint_model_name(model_name: str) -> bool:
    """Return True when ``model_name`` starts with the name of a configured endpoint and a slash."""
    if not isinstance(model_name, str) or "/" not in model_name:
        return False
    prefix = model_name.split("/", 1)[0].lower()
    return prefix in configured_endpoint_names()


def _reserved_prefixes() -> set[str]:
    """Vendor prefixes of the OpenRouter catalog and other routes. An endpoint must not reuse one."""
    reserved = {"chatgpt", "openrouter", "tinker"}
    catalog = Path(__file__).resolve().parents[2] / "conf" / "openrouter_models.json"
    try:
        for model in json.loads(catalog.read_text(encoding="utf-8")).get("models", []):
            name = model.get("model_name", "")
            if "/" in name:
                reserved.add(name.split("/", 1)[0].lower())
    except Exception:  # noqa: BLE001 - the check is a guard; a missing catalog only weakens it
        pass
    return reserved


def _require(condition: bool, where: str, message: str) -> None:
    if not condition:
        raise EndpointConfigError(f"{where}: {message}")


def _positive_number(value: Any, where: str, key: str) -> float:
    _require(
        isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0,
        where,
        f"'{key}' must be a number greater than 0",
    )
    return float(value)


class EndpointProfileRegistry:
    """Load and validate the endpoint profile file.

    The registry holds three maps: endpoint name -> EndpointConfig, PAL model name -> ModelCapabilities, and
    PAL model name -> EndpointModel (route identity). Aliases resolve case-insensitively, but the served ID
    that goes on the wire is always the exact string from the file.
    """

    def __init__(self, path: Path | None = None, data: dict | None = None) -> None:
        self.path = path if path is not None else config_path()
        self.endpoints: dict[str, EndpointConfig] = {}
        self.model_map: dict[str, ModelCapabilities] = {}
        self.routes: dict[str, EndpointModel] = {}
        self.alias_map: dict[str, str] = {}
        if data is None:
            data = self._read()
        self._parse(data)

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------
    def _read(self) -> dict:
        if not self.path:
            return {"endpoints": []}
        if not self.path.is_file():
            raise EndpointConfigError(f"{CONFIG_ENV_VAR}={self.path} does not name a readable file")
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise EndpointConfigError(f"{self.path}: not valid JSON ({exc})") from exc

    def _parse(self, data: Any) -> None:
        _require(isinstance(data, dict), "endpoint profiles", "the file must hold a JSON object")
        endpoints = data.get("endpoints", [])
        _require(isinstance(endpoints, list), "endpoint profiles", "'endpoints' must be a list")
        reserved = _reserved_prefixes()
        for index, raw in enumerate(endpoints):
            endpoint = self._parse_endpoint(raw, index, reserved)
            self.endpoints[endpoint.name] = endpoint

    def _parse_endpoint(self, raw: Any, index: int, reserved: set[str]) -> EndpointConfig:
        where = f"endpoints[{index}]"
        _require(isinstance(raw, dict), where, "must be an object")
        name = raw.get("name")
        _require(isinstance(name, str) and bool(_NAME_RE.match(name)), where, "'name' must match [A-Za-z0-9._-]")
        where = f"endpoint '{name}'"
        _require(name not in self.endpoints, where, "the name is used twice")
        _require(name.lower() not in reserved, where, f"'{name}' is a vendor prefix of another route; pick another")

        unknown = set(raw) - _ENDPOINT_KEYS
        _require(not unknown, where, f"unknown keys {sorted(unknown)}")

        engine = raw.get("engine")
        _require(engine in ENGINES, where, f"'engine' must be one of {sorted(ENGINES)}")
        transport = ENGINES[engine]

        base_url = raw.get("base_url")
        if transport == "openai":
            _require(
                isinstance(base_url, str) and base_url.startswith(("http://", "https://")),
                where,
                "'base_url' must be an http(s) URL",
            )
        if transport in ("bedrock", "sagemaker"):
            _require(isinstance(raw.get("region"), str) and raw["region"], where, "'region' is required")
        if transport == "sagemaker":
            _require(
                isinstance(raw.get("endpoint_name"), str) and raw["endpoint_name"],
                where,
                "'endpoint_name' (the SageMaker endpoint) is required",
            )

        auth = self._parse_auth(raw.get("auth"), where, transport)

        headers = raw.get("headers") or {}
        _require(
            isinstance(headers, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()),
            where,
            "'headers' must map strings to strings",
        )
        secret = {k for k in headers if k.lower() in _SECRET_HEADERS}
        _require(not secret, where, f"put credentials in 'auth', not in 'headers' ({sorted(secret)})")

        endpoint = EndpointConfig(
            name=name,
            engine=engine,
            transport=transport,
            base_url=base_url.rstrip("/") if isinstance(base_url, str) else None,
            auth=auth,
            headers=dict(headers),
            stream=bool(raw.get("stream", True)),
            stream_usage=bool(raw.get("stream_usage", True)),
            connect_timeout_s=_positive_number(raw.get("connect_timeout_s", 10), where, "connect_timeout_s"),
            idle_timeout_s=_positive_number(raw.get("idle_timeout_s", 300), where, "idle_timeout_s"),
            max_attempts=int(_positive_number(raw.get("max_attempts", 2), where, "max_attempts")),
            region=raw.get("region"),
            profile=raw.get("profile"),
            endpoint_name=raw.get("endpoint_name"),
            inference_component=raw.get("inference_component"),
            target_variant=raw.get("target_variant"),
            description=str(raw.get("description", "")),
        )

        models = raw.get("models")
        _require(isinstance(models, list) and models, where, "'models' must be a non-empty list")
        for model_index, model_raw in enumerate(models):
            self._parse_model(endpoint, model_raw, f"{where} models[{model_index}]")
        return endpoint

    def _parse_auth(self, raw: Any, where: str, transport: str) -> EndpointAuth:
        if raw is None:
            return EndpointAuth(type="aws" if transport in ("bedrock", "sagemaker") else "none")
        _require(isinstance(raw, dict), where, "'auth' must be an object")
        unknown = set(raw) - {"type", "env", "header", "scope"}
        _require(not unknown, where, f"unknown auth keys {sorted(unknown)}")
        auth_type = raw.get("type", "none")
        _require(auth_type in AUTH_TYPES, where, f"auth 'type' must be one of {sorted(AUTH_TYPES)}")
        if transport in ("bedrock", "sagemaker"):
            _require(auth_type == "aws", where, "Bedrock and SageMaker endpoints use auth type 'aws'")
        else:
            _require(auth_type != "aws", where, "auth type 'aws' is only for the bedrock and sagemaker engines")
        env = raw.get("env")
        if auth_type in ("bearer", "api-key"):
            _require(
                isinstance(env, str) and bool(_ENV_RE.match(env)),
                where,
                "auth 'env' must name the environment variable that holds the secret (not the secret)",
            )
        if auth_type == "entra":
            _require(
                isinstance(raw.get("scope"), str) and raw["scope"].endswith("/.default"),
                where,
                "auth 'scope' must be a token scope that ends in /.default",
            )
        return EndpointAuth(type=auth_type, env=env, header=raw.get("header"), scope=raw.get("scope"))

    def _parse_model(self, endpoint: EndpointConfig, raw: Any, where: str) -> None:
        _require(isinstance(raw, dict), where, "must be an object")
        served_id = raw.get("served_id")
        _require(
            isinstance(served_id, str) and served_id.strip() == served_id and served_id,
            where,
            "'served_id' must be the exact model ID that the server reports (no surrounding spaces)",
        )
        model_name = raw.get("model_name") or f"{endpoint.name}/{served_id}"
        _require(
            model_name.split("/", 1)[0] == endpoint.name if "/" in model_name else True,
            where,
            f"a 'model_name' with a slash must start with '{endpoint.name}/'",
        )
        where = f"{where} ({model_name})"
        _require(model_name.lower() not in self.alias_map, where, "the PAL model name is used twice")
        _require(
            all(self.routes[other].served_id != served_id for other in endpoint.model_names),
            where,
            "this endpoint lists the served_id twice",
        )

        unknown = set(raw) - CAPABILITY_FIELD_NAMES - _MODEL_IDENTITY_KEYS - {"model_name"}
        _require(not unknown, where, f"unknown keys {sorted(unknown)}")
        _require("max_tokens" not in raw, where, "use 'max_output_tokens', not 'max_tokens'")

        parser = raw.get("reasoning_parser", "think-tags")
        _require(parser in REASONING_PARSERS, where, f"'reasoning_parser' must be one of {sorted(REASONING_PARSERS)}")

        for key in ("context_window", "max_output_tokens"):
            value = raw.get(key)
            _require(
                isinstance(value, int) and not isinstance(value, bool) and value > 0,
                where,
                f"'{key}' is required: the limit that this server is configured with",
            )

        capability_fields = {k: v for k, v in raw.items() if k in CAPABILITY_FIELD_NAMES}
        capability_fields.pop("provider", None)
        capability_fields["model_name"] = model_name
        capability_fields.setdefault("friendly_name", f"{endpoint.name} ({served_id})")
        # A private or local model joins auto mode only when its entry asks for it.
        capability_fields.setdefault("auto_selectable", False)
        constraint = capability_fields.get("temperature_constraint")
        capability_fields["temperature_constraint"] = TemperatureConstraint.create(
            constraint if isinstance(constraint, str) else "range"
        )
        aliases = capability_fields.get("aliases") or []
        _require(
            isinstance(aliases, list) and all(isinstance(a, str) and a for a in aliases),
            where,
            "'aliases' must be a list of names",
        )
        capability_fields["aliases"] = list(aliases)
        description = capability_fields.get("description") or ""
        if not description:
            parts = [f"{served_id} on the {endpoint.engine} endpoint '{endpoint.name}'"]
            if raw.get("quantization"):
                parts.append(f"quantization {raw['quantization']}")
            capability_fields["description"] = ", ".join(parts)

        try:
            capability = ModelCapabilities(provider=ProviderType.ENDPOINTS, **capability_fields)
        except TypeError as exc:
            raise EndpointConfigError(f"{where}: {exc}") from exc

        self.model_map[model_name] = capability
        self.routes[model_name] = EndpointModel(
            model_name=model_name,
            endpoint=endpoint.name,
            served_id=served_id,
            family=raw.get("family"),
            quantization=raw.get("quantization"),
            artifact=raw.get("artifact"),
            runtime=raw.get("runtime"),
            reasoning_parser=parser,
        )
        endpoint.model_names.append(model_name)
        self.alias_map[model_name.lower()] = model_name
        for alias in aliases:
            key = alias.lower()
            _require(
                key not in self.alias_map or self.alias_map[key] == model_name,
                where,
                f"alias '{alias}' is used by '{self.alias_map.get(key)}' too",
            )
            self.alias_map[key] = model_name

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------
    def resolve(self, name_or_alias: str) -> ModelCapabilities | None:
        canonical = self.alias_map.get((name_or_alias or "").lower())
        return self.model_map.get(canonical) if canonical else None

    def canonical_name(self, name_or_alias: str) -> str | None:
        return self.alias_map.get((name_or_alias or "").lower())

    def route(self, model_name: str) -> EndpointModel | None:
        canonical = self.canonical_name(model_name)
        return self.routes.get(canonical) if canonical else None

    def endpoint_for(self, model_name: str) -> EndpointConfig | None:
        route = self.route(model_name)
        return self.endpoints.get(route.endpoint) if route else None

    def list_models(self) -> list[str]:
        return list(self.model_map)
