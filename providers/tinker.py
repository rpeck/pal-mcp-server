"""Thinking Machines Tinker serving: native OpenAI-compatible route for the Inkling family (and Qwen4-35B-A3B).

Base URL: https://serving.thinkingmachines.dev/prod/oai/api/v1 (override with TINKER_BASE_URL); key in
TINKER_API_KEY, sent as a bearer token. Model names are Tinker serving IDs such as
``thinkingmachines/Inkling-2-Small:peft:262144:serving``; the ID encodes the context tier (262144 = 256K) and
goes to the server exactly as written. A serving ID alone samples the base model: base inference never starts a
training session or saves a checkpoint.

A saved LoRA fine-tune is a conf entry with ``checkpoint_env`` (see providers/registries/tinker.py). A model
name that contains a checkpoint path is refused, so the path does not reach logs or another route.
"""

import logging
import re
from typing import ClassVar

from utils.env import get_env

from .openai_compatible import OpenAICompatibleProvider
from .registries.tinker import TinkerModelRegistry
from .registry_provider_mixin import RegistryBackedProviderMixin
from .shared import ModelCapabilities, ProviderType

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://serving.thinkingmachines.dev/prod/oai/api/v1"
_CHECKPOINT_RE = re.compile(r"tinker://[^\s'\"]+")


def redact_checkpoint_paths(value):
    """Return ``value`` with every tinker:// checkpoint path replaced; dicts and lists are copied."""
    if isinstance(value, str):
        return _CHECKPOINT_RE.sub("tinker://<redacted>", value)
    if isinstance(value, dict):
        return {k: redact_checkpoint_paths(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(redact_checkpoint_paths(v) for v in value)
    return value


class _RedactCheckpointFilter(logging.Filter):
    """The OpenAI SDK logs each request body at DEBUG; remove checkpoint paths from those records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = redact_checkpoint_paths(record.args)
        if isinstance(record.msg, str) and "tinker://" in record.msg:
            record.msg = redact_checkpoint_paths(record.msg)
        return True


def _install_redaction() -> None:
    for name in ("openai", "openai._base_client", "httpx"):
        target = logging.getLogger(name)
        if not any(isinstance(f, _RedactCheckpointFilter) for f in target.filters):
            target.addFilter(_RedactCheckpointFilter())


class TinkerModelProvider(RegistryBackedProviderMixin, OpenAICompatibleProvider):
    """Thinking Machines Tinker serving over its OpenAI-compatible API."""

    FRIENDLY_NAME = "Thinking Machines (Tinker)"
    REGISTRY_CLASS = TinkerModelRegistry
    MODEL_CAPABILITIES: ClassVar[dict[str, ModelCapabilities]] = {}

    def __init__(self, api_key: str, **kwargs):
        kwargs.setdefault("base_url", get_env("TINKER_BASE_URL") or DEFAULT_BASE_URL)
        self._ensure_registry()
        _install_redaction()
        super().__init__(api_key, **kwargs)
        self._invalidate_capability_cache()

    def get_provider_type(self) -> ProviderType:
        return ProviderType.TINKER

    def _resolve_model_name(self, model_name: str) -> str:
        if ";" in model_name or "tinker://" in model_name:
            raise ValueError(
                "Tinker checkpoint paths are not accepted in a model name. Add a conf entry with "
                "'checkpoint_env' (the variable that holds the tinker:// path) and call it by its name."
            )
        return super()._resolve_model_name(model_name)

    def _augment_completion_params(self, completion_params: dict, resolved_model: str) -> None:
        """Send the serving ID, plus the checkpoint path from the environment for a fine-tune entry."""
        entry = (self._registry.get_entry(resolved_model) if self._registry else None) or {}
        serving_id = entry.get("serving_id")
        checkpoint_env = entry.get("checkpoint_env")
        if not serving_id and not checkpoint_env:
            return
        wire = serving_id or resolved_model
        if checkpoint_env:
            path = (get_env(checkpoint_env) or "").strip()
            if not path.startswith("tinker://"):
                raise ValueError(
                    f"{resolved_model} needs a tinker:// checkpoint path in {checkpoint_env}; it is not set or "
                    "does not start with tinker://."
                )
            wire = f"{wire};{path}"
        completion_params["model"] = wire


TinkerModelProvider._ensure_registry()
