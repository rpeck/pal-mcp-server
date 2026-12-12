"""Registry loader for Thinking Machines (Tinker serving) model capabilities."""

from __future__ import annotations

from ..shared import ModelCapabilities, ProviderType
from .base import CAPABILITY_FIELD_NAMES, CapabilityModelRegistry


class TinkerModelRegistry(CapabilityModelRegistry):
    """Capability registry backed by ``conf/tinker_models.json``.

    Two optional fields name a saved fine-tune instead of the base model:

    - ``serving_id``: the Tinker serving model ID to send (default: ``model_name``).
    - ``checkpoint_env``: the environment variable that holds a ``tinker://...`` checkpoint path. PAL sends
      ``<serving_id>;<path>``, so the path never appears in a model name, in this file or in PAL's logs.
    """

    EXTRA_KEYS = {"serving_id", "checkpoint_env"}

    def __init__(self, config_path: str | None = None) -> None:
        super().__init__(
            env_var_name="TINKER_MODELS_CONFIG_PATH",
            default_filename="tinker_models.json",
            provider=ProviderType.TINKER,
            friendly_prefix="Tinker ({model})",
            config_path=config_path,
        )

    def _extra_keys(self) -> set[str]:
        return set(self.EXTRA_KEYS)

    def _finalise_entry(self, entry: dict) -> tuple[ModelCapabilities, dict]:
        filtered = {k: v for k, v in entry.items() if k in CAPABILITY_FIELD_NAMES}
        filtered.setdefault("provider", ProviderType.TINKER)
        extras = {k: entry[k] for k in self.EXTRA_KEYS if entry.get(k)}
        return ModelCapabilities(**filtered), extras
