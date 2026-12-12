"""Gemini model provider implementation."""

import base64
import logging
import time
from typing import TYPE_CHECKING, Any, ClassVar, Optional

if TYPE_CHECKING:
    from tools.models import ToolModelCategory

from google import genai
from google.genai import types

from utils.env import get_env
from utils.image_utils import validate_image
from utils.model_calls import raise_if_cancelled

from .base import ModelProvider
from .registries.gemini import GeminiModelRegistry
from .registry_provider_mixin import RegistryBackedProviderMixin
from .shared import ModelCapabilities, ModelResponse, ProviderType
from .shared.effort import resolve_reasoning_effort

logger = logging.getLogger(__name__)

# google-genai 3.x follows continuation tokens itself and merges the parts into one response. PAL turns
# that off and follows the tokens in generate_content, so that it can log each request (issue #58).
_SDK_HAS_CONTINUATION = "automatic_continuation" in getattr(types.GenerateContentConfig, "model_fields", {})
_SDK_HAS_THINKING_LEVEL = "thinking_level" in getattr(types.ThinkingConfig, "model_fields", {})


class GeminiThinkingExhaustedError(RuntimeError):
    """The model used its whole output limit for thinking, so the answer is empty.

    generate_content raises it after the request, outside the retry loop: a retry with the same settings
    takes as long and fails in the same way.
    """


class GeminiModelProvider(RegistryBackedProviderMixin, ModelProvider):
    """First-party Gemini integration built on the official Google SDK.

    The provider advertises detailed thinking-mode budgets, handles optional
    custom endpoints, and performs image pre-processing before forwarding a
    request to the Gemini APIs.
    """

    REGISTRY_CLASS = GeminiModelRegistry
    MODEL_CAPABILITIES: ClassVar[dict[str, ModelCapabilities]] = {}

    # Thinking mode configurations - percentages of model's max_thinking_tokens
    # These percentages work across all models that support thinking
    THINKING_BUDGETS = {
        "minimal": 0.005,  # 0.5% of max - minimal thinking for fast responses
        "low": 0.08,  # 8% of max - light reasoning tasks
        "medium": 0.33,  # 33% of max - balanced reasoning (default)
        "high": 0.67,  # 67% of max - complex analysis
        "max": 1.0,  # 100% of max - full thinking budget
    }

    # The largest thinking_budget that the Gemini API accepts. A larger value gets HTTP 400 (issue #47).
    MAX_THINKING_BUDGET = 65535

    # Gemini thinking levels for the effort names in providers/shared/effort.py. A model that declares
    # effort_levels gets ThinkingConfig(thinking_level=...) instead of a thinking_budget: Gemini 4 did not
    # keep to a thinking_budget on a long review (issue #58). "max" clamps to the highest declared level.
    THINKING_LEVELS = {"minimal": "MINIMAL", "low": "LOW", "medium": "MEDIUM", "high": "HIGH"}

    # The most generateContent requests (the first one and its continuations) for one call.
    MAX_CONTINUATION_REQUESTS = 16

    def __init__(self, api_key: str, **kwargs):
        """Initialize Gemini provider with API key and optional base URL."""
        self._ensure_registry()
        super().__init__(api_key, **kwargs)
        self._client = None
        self._token_counters = {}  # Cache for token counting
        self._base_url = kwargs.get("base_url", None)  # Optional custom endpoint
        self._timeout_override = self._resolve_http_timeout()
        self._invalidate_capability_cache()

    # ------------------------------------------------------------------
    # Capability surface
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Client access
    # ------------------------------------------------------------------

    @property
    def client(self):
        """Lazy initialization of Gemini client."""
        if self._client is None:
            http_options_kwargs: dict[str, object] = {}
            if self._base_url:
                http_options_kwargs["base_url"] = self._base_url
            if self._timeout_override is not None:
                http_options_kwargs["timeout"] = self._timeout_override

            if http_options_kwargs:
                http_options = types.HttpOptions(**http_options_kwargs)
                logger.debug(
                    "Initializing Gemini client with options: base_url=%s timeout=%s",
                    http_options_kwargs.get("base_url"),
                    http_options_kwargs.get("timeout"),
                )
                self._client = genai.Client(api_key=self.api_key, http_options=http_options)
            else:
                self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _resolve_http_timeout(self) -> Optional[float]:
        """Compute timeout override from shared custom timeout environment variables."""

        timeouts: list[float] = []
        for env_var in [
            "CUSTOM_CONNECT_TIMEOUT",
            "CUSTOM_READ_TIMEOUT",
            "CUSTOM_WRITE_TIMEOUT",
            "CUSTOM_POOL_TIMEOUT",
        ]:
            raw_value = get_env(env_var)
            if raw_value:
                try:
                    timeouts.append(float(raw_value))
                except (TypeError, ValueError):
                    logger.warning("Invalid %s value '%s'; ignoring.", env_var, raw_value)

        if timeouts:
            # Use the largest timeout to best approximate long-running requests
            resolved = max(timeouts)
            logger.debug("Using custom Gemini HTTP timeout: %ss", resolved)
            return resolved

        return None

    # ------------------------------------------------------------------
    # Request execution
    # ------------------------------------------------------------------

    def generate_content(
        self,
        prompt: str,
        model_name: str,
        system_prompt: Optional[str] = None,
        temperature: float = 1.0,
        max_output_tokens: Optional[int] = None,
        thinking_mode: str = "medium",
        images: Optional[list[str]] = None,
        **kwargs,
    ) -> ModelResponse:
        """
        Generate content using Gemini model.

        Args:
            prompt: The main user prompt/query to send to the model
            model_name: Canonical model name or its alias (e.g., "gemini-2.5-pro", "flash", "pro")
            system_prompt: Optional system instructions to prepend to the prompt for context/behavior
            temperature: Controls randomness in generation (0.0=deterministic, 1.0=creative), default 0.3
            max_output_tokens: Optional maximum number of tokens to generate in the response
            thinking_mode: Thinking budget level for models that support it ("minimal", "low", "medium", "high", "max"), default "medium"
            images: Optional list of image paths or data URLs to include with the prompt (for vision models)
            **kwargs: Additional keyword arguments (reserved for future use)

        Returns:
            ModelResponse: Contains the generated content, token usage stats, model metadata, and safety information
        """
        # Validate parameters and fetch capabilities
        self.validate_parameters(model_name, temperature)
        capabilities = self.get_capabilities(model_name)
        capability_map = self.get_all_model_capabilities()

        resolved_model_name = self._resolve_model_name(model_name)

        # Prepare content parts (text and potentially images)
        parts = []

        # Add system and user prompts as text
        if system_prompt:
            full_prompt = f"{system_prompt}\n\n{prompt}"
        else:
            full_prompt = prompt

        parts.append({"text": full_prompt})

        # Add images if provided and model supports vision
        if images and capabilities.supports_images:
            for image_path in images:
                try:
                    image_part = self._process_image(image_path)
                    if image_part:
                        parts.append(image_part)
                except Exception as e:
                    logger.warning(f"Failed to process image {image_path}: {e}")
                    # Continue with other images and text
                    continue
        elif images and not capabilities.supports_images:
            logger.warning(f"Model {resolved_model_name} does not support images, ignoring {len(images)} image(s)")

        # Create contents structure
        contents = [{"parts": parts}]

        # Gemini 3 Pro Preview currently rejects medium thinking budgets; bump to high.
        effective_thinking_mode = thinking_mode
        if resolved_model_name == "gemini-3-pro-preview" and thinking_mode == "medium":
            logger.debug(
                "Overriding thinking mode 'medium' with 'high' for %s due to launch limitation",
                resolved_model_name,
            )
            effective_thinking_mode = "high"

        # Prepare generation config
        generation_config = types.GenerateContentConfig(
            temperature=temperature,
            candidate_count=1,
        )

        # Add max output tokens if specified. Otherwise send the model's output_token_budget, if it has one:
        # the API default was too small for Gemini 4 Carbon at HIGH on a long review (issue #58). Thinking
        # tokens count against this limit. The continuation requests keep the value (model_copy below).
        if max_output_tokens:
            generation_config.max_output_tokens = max_output_tokens
        elif capabilities.output_token_budget > 0:
            generation_config.max_output_tokens = capabilities.output_token_budget

        # Add thinking configuration for models that support it. A model that declares effort_levels gets a
        # thinking level; the other thinking models get a budget, a fraction of max_thinking_tokens.
        reasoning_effort, thinking_level = self._resolve_thinking_level(effective_thinking_mode, capabilities)
        thinking_description = None
        if thinking_level:
            generation_config.thinking_config = types.ThinkingConfig(thinking_level=thinking_level)
            thinking_description = f"thinking_level={thinking_level}"
        elif capabilities.supports_extended_thinking and effective_thinking_mode in self.THINKING_BUDGETS:
            # Get model's max thinking tokens and calculate actual budget
            model_config = capability_map.get(resolved_model_name)
            if model_config and model_config.max_thinking_tokens > 0:
                max_thinking_tokens = model_config.max_thinking_tokens
                actual_thinking_budget = min(
                    int(max_thinking_tokens * self.THINKING_BUDGETS[effective_thinking_mode]),
                    self.MAX_THINKING_BUDGET,
                )
                generation_config.thinking_config = types.ThinkingConfig(thinking_budget=actual_thinking_budget)
                thinking_description = f"thinking_budget={actual_thinking_budget}"

        if _SDK_HAS_CONTINUATION:
            generation_config.automatic_continuation = False

        # Retry logic with progressive delays. Each generateContent request has its own retries, so a failed
        # continuation request resumes from its continuation token, not from the start.
        max_retries = 4  # Total of 4 attempts
        retry_delays = [1, 3, 5, 8]  # Progressive delays: 1s, 3s, 5s, 8s
        attempt_counter = {"value": 0}
        log_prefix = f"Gemini API ({resolved_model_name})"

        try:
            responses = self._generate_with_continuation(
                model_name=resolved_model_name,
                contents=contents,
                generation_config=generation_config,
                thinking_description=thinking_description,
                max_retries=max_retries,
                retry_delays=retry_delays,
                attempt_counter=attempt_counter,
                log_prefix=log_prefix,
            )
        except Exception as exc:
            attempts = max(attempt_counter["value"], 1)
            error_msg = (
                f"Gemini API error for model {resolved_model_name} after {attempts} attempt"
                f"{'s' if attempts > 1 else ''}: {exc}"
            )
            raise RuntimeError(error_msg) from exc

        response = responses[-1]
        text = "".join(self._response_text(r) for r in responses)
        usage = self._sum_usage(responses)

        finish_reason_str = "UNKNOWN"
        is_blocked_by_safety = False
        safety_feedback_details = None

        if response.candidates:
            candidate = response.candidates[0]

            try:
                finish_reason_enum = candidate.finish_reason
                if finish_reason_enum:
                    try:
                        finish_reason_str = finish_reason_enum.name
                    except AttributeError:
                        finish_reason_str = str(finish_reason_enum)
                else:
                    finish_reason_str = "STOP"
            except AttributeError:
                finish_reason_str = "STOP"

            if not text:
                try:
                    safety_ratings = candidate.safety_ratings
                    if safety_ratings:
                        for rating in safety_ratings:
                            try:
                                if rating.blocked:
                                    is_blocked_by_safety = True
                                    category_name = "UNKNOWN"
                                    probability_name = "UNKNOWN"

                                    try:
                                        category_name = rating.category.name
                                    except (AttributeError, TypeError):
                                        pass

                                    try:
                                        probability_name = rating.probability.name
                                    except (AttributeError, TypeError):
                                        pass

                                    safety_feedback_details = (
                                        f"Category: {category_name}, Probability: {probability_name}"
                                    )
                                    break
                            except (AttributeError, TypeError):
                                continue
                except (AttributeError, TypeError):
                    pass

        elif response.candidates is not None and len(response.candidates) == 0:
            is_blocked_by_safety = True
            finish_reason_str = "SAFETY"
            safety_feedback_details = "Prompt blocked, reason unavailable"

            try:
                prompt_feedback = response.prompt_feedback
                if prompt_feedback and prompt_feedback.block_reason:
                    try:
                        block_reason_name = prompt_feedback.block_reason.name
                    except AttributeError:
                        block_reason_name = str(prompt_feedback.block_reason)
                    safety_feedback_details = f"Prompt blocked, reason: {block_reason_name}"
            except (AttributeError, TypeError):
                pass

        if finish_reason_str == "MAX_TOKENS":
            thinking_tokens = usage.get("thinking_tokens", 0)
            output_tokens = usage.get("output_tokens", 0)
            if not text.strip():
                # Outside the retries on purpose: the same request again thinks as long and fails the same way.
                raise GeminiThinkingExhaustedError(
                    f"Gemini model {resolved_model_name} used its whole output limit for thinking "
                    f"({thinking_tokens:,} thinking tokens, {output_tokens:,} answer tokens, "
                    f"finish_reason=MAX_TOKENS), so the answer is empty. Send the request again with a lower "
                    f"thinking_mode (for example 'medium' or 'low'), or with a smaller or narrower request."
                )
            logger.warning(
                "%s: the answer stopped at the output limit (finish_reason=MAX_TOKENS, %s thinking tokens, "
                "%s answer tokens); the answer can be incomplete",
                log_prefix,
                f"{thinking_tokens:,}",
                f"{output_tokens:,}",
            )

        return ModelResponse(
            content=text,
            usage=usage,
            model_name=resolved_model_name,
            friendly_name="Gemini",
            provider=ProviderType.GOOGLE,
            metadata={
                "thinking_mode": effective_thinking_mode if capabilities.supports_extended_thinking else None,
                "reasoning_effort": reasoning_effort,
                "thinking_level": thinking_level,
                "finish_reason": finish_reason_str,
                "is_blocked_by_safety": is_blocked_by_safety,
                "safety_feedback": safety_feedback_details,
                "request_count": len(responses),
            },
        )

    def _resolve_thinking_level(
        self, thinking_mode: Optional[str], capabilities: ModelCapabilities
    ) -> tuple[Optional[str], Optional[str]]:
        """Return (effort, Gemini thinking level) to send, or (None, None) to use the thinking budget.

        A model gets a level only when it supports thinking and declares effort_levels. The tool's
        thinking_mode is clamped to those levels (see providers/shared/effort.py).
        """
        if not capabilities.supports_extended_thinking or not capabilities.effort_levels:
            return None, None
        if not _SDK_HAS_THINKING_LEVEL:
            logger.warning(
                "google-genai %s has no ThinkingConfig.thinking_level; %s gets a thinking_budget. "
                "Update google-genai to send thinking levels.",
                getattr(genai, "__version__", "unknown"),
                capabilities.model_name,
            )
            return None, None
        effort = resolve_reasoning_effort(thinking_mode, capabilities)
        thinking_level = self.THINKING_LEVELS.get(effort) if effort else None
        return (effort, thinking_level) if thinking_level else (None, None)

    def _generate_with_continuation(
        self,
        *,
        model_name: str,
        contents: list,
        generation_config: types.GenerateContentConfig,
        thinking_description: Optional[str],
        max_retries: int,
        retry_delays: list[float],
        attempt_counter: dict,
        log_prefix: str,
    ) -> list[Any]:
        """Send the request, then follow continuation tokens until the model finishes.

        Returns the response of each generateContent request, in order. PAL follows the tokens itself
        (automatic_continuation is off) so that it can log each request: when it starts, and its finish
        reason, continuation token and token usage when it ends. Without these logs, a long Gemini call
        looked like a hang (issue #58).
        """
        responses: list[Any] = []
        config = generation_config

        while True:
            request_number = len(responses) + 1
            if request_number > 1:
                raise_if_cancelled()  # The client canceled the call during the previous request.

            logger.info(
                "%s: request %d started (%s)",
                log_prefix,
                request_number,
                "continuation" if request_number > 1 else (thinking_description or "no thinking config"),
            )
            started = time.monotonic()

            def _attempt(request_config=config):
                attempt_counter["value"] += 1
                return self.client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=request_config,
                )

            response = self._run_with_retries(
                operation=_attempt,
                max_attempts=max_retries,
                delays=retry_delays,
                log_prefix=log_prefix,
            )
            responses.append(response)

            continuation_token = self._continuation_token(response)
            self._log_request_result(log_prefix, request_number, response, continuation_token, started)

            if not continuation_token:
                return responses
            if request_number >= self.MAX_CONTINUATION_REQUESTS:
                raise RuntimeError(
                    f"the model still asked for a continuation after {request_number} requests; " "PAL stopped the call"
                )
            config = generation_config.model_copy(update={"continuation_token": continuation_token})

    @staticmethod
    def _finish_reason_name(response) -> Optional[str]:
        """Return the finish reason name of the first candidate, or None when there is none."""
        try:
            finish_reason = response.candidates[0].finish_reason
        except (AttributeError, IndexError, TypeError):
            return None
        if finish_reason is None:
            return None
        return getattr(finish_reason, "name", None) or str(finish_reason)

    @classmethod
    def _continuation_token(cls, response) -> Optional[bytes]:
        """Return the continuation token to resume from, or None when the generation is complete.

        Follows the rule of google-genai 3.x: resume only when the first candidate has a token and its
        finish reason is CONTINUATION or absent. An older SDK has no continuation_token field, so the
        result is None.
        """
        if not _SDK_HAS_CONTINUATION:
            return None
        try:
            candidate = response.candidates[0]
        except (AttributeError, IndexError, TypeError):
            return None
        token = getattr(candidate, "continuation_token", None)
        if not token or not isinstance(token, (bytes, str)):
            return None
        if cls._finish_reason_name(response) in (None, "CONTINUATION"):
            return token
        return None

    def _log_request_result(self, log_prefix: str, request_number: int, response, continuation_token, started) -> None:
        """Log the finish reason, the continuation token and the token usage of one generateContent request."""
        usage = self._extract_usage(response)

        def count(key: str) -> str:
            value = usage.get(key)
            return f"{value:,}" if isinstance(value, int) else "?"

        logger.info(
            "%s: request %d ended after %.1fs: finish_reason=%s continuation_token=%s "
            "prompt_tokens=%s thinking_tokens=%s output_tokens=%s",
            log_prefix,
            request_number,
            time.monotonic() - started,
            self._finish_reason_name(response) or "none",
            "yes" if continuation_token else "no",
            count("input_tokens"),
            count("thinking_tokens"),
            count("output_tokens"),
        )

    @staticmethod
    def _response_text(response) -> str:
        """Return the answer text of one response (thought parts are not included), or an empty string."""
        try:
            return response.text or ""
        except (AttributeError, ValueError):
            return ""

    def _sum_usage(self, responses: list[Any]) -> dict[str, int]:
        """Add up the token usage of the requests of one call.

        The output and thinking tokens of each request are added. The input tokens come from the first
        request, as in google-genai, which reports the prompt of the initial request for a continued call.
        """
        if len(responses) == 1:
            return self._extract_usage(responses[0])

        usage: dict[str, int] = {}
        per_request = [self._extract_usage(r) for r in responses]
        if "input_tokens" in per_request[0]:
            usage["input_tokens"] = per_request[0]["input_tokens"]
        for key in ("output_tokens", "thinking_tokens"):
            values = [u[key] for u in per_request if key in u]
            if values:
                usage[key] = sum(values)
        if "input_tokens" in usage and "output_tokens" in usage:
            usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
        return usage

    def get_provider_type(self) -> ProviderType:
        """Get the provider type."""
        return ProviderType.GOOGLE

    def _extract_usage(self, response) -> dict[str, int]:
        """Extract token usage from Gemini response."""
        usage = {}

        # Try to extract usage metadata from response
        # Note: The actual structure depends on the SDK version and response format
        try:
            metadata = response.usage_metadata
            if metadata:
                # Extract token counts with explicit None checks
                input_tokens = None
                output_tokens = None

                try:
                    value = metadata.prompt_token_count
                    if value is not None:
                        input_tokens = value
                        usage["input_tokens"] = value
                except (AttributeError, TypeError):
                    pass

                try:
                    value = metadata.candidates_token_count
                    if value is not None:
                        output_tokens = value
                        usage["output_tokens"] = value
                except (AttributeError, TypeError):
                    pass

                # Thinking tokens count against the output limit, but not in candidates_token_count.
                try:
                    value = metadata.thoughts_token_count
                    if isinstance(value, int) and not isinstance(value, bool):
                        usage["thinking_tokens"] = value
                except (AttributeError, TypeError):
                    pass

                # Calculate total only if both values are available and valid
                if input_tokens is not None and output_tokens is not None:
                    usage["total_tokens"] = input_tokens + output_tokens
        except (AttributeError, TypeError):
            # response doesn't have usage_metadata
            pass

        return usage

    def _is_error_retryable(self, error: Exception) -> bool:
        """Determine if an error should be retried based on structured error codes.

        Uses Gemini API error structure instead of text pattern matching for reliability.

        Args:
            error: Exception from Gemini API call

        Returns:
            True if error should be retried, False otherwise
        """
        error_str = str(error).lower()

        # Check for 429 errors first - these need special handling
        if "429" in error_str or "quota" in error_str or "resource_exhausted" in error_str:
            # For Gemini, check for specific non-retryable error indicators
            # These typically indicate permanent failures or quota/size limits
            non_retryable_indicators = [
                "quota exceeded",
                "resource exhausted",
                "context length",
                "token limit",
                "request too large",
                "invalid request",
                "quota_exceeded",
                "resource_exhausted",
            ]

            # Also check if this is a structured error from Gemini SDK
            try:
                # Try to access error details if available
                error_details = None
                try:
                    error_details = error.details
                except AttributeError:
                    try:
                        error_details = error.reason
                    except AttributeError:
                        pass

                if error_details:
                    error_details_str = str(error_details).lower()
                    # Check for non-retryable error codes/reasons
                    if any(indicator in error_details_str for indicator in non_retryable_indicators):
                        logger.debug(f"Non-retryable Gemini error: {error_details}")
                        return False
            except Exception:
                pass

            # Check main error string for non-retryable patterns
            if any(indicator in error_str for indicator in non_retryable_indicators):
                logger.debug(f"Non-retryable Gemini error based on message: {error_str[:200]}...")
                return False

            # If it's a 429/quota error but doesn't match non-retryable patterns, it might be retryable rate limiting
            logger.debug(f"Retryable Gemini rate limiting error: {error_str[:100]}...")
            return True

        # For non-429 errors, check if they're retryable
        retryable_indicators = [
            "timeout",
            "connection",
            "network",
            "temporary",
            "unavailable",
            "retry",
            "internal error",
            "408",  # Request timeout
            "500",  # Internal server error
            "502",  # Bad gateway
            "503",  # Service unavailable
            "504",  # Gateway timeout
            "ssl",  # SSL errors
            "handshake",  # Handshake failures
        ]

        return any(indicator in error_str for indicator in retryable_indicators)

    def _process_image(self, image_path: str) -> Optional[dict]:
        """Process an image for Gemini API."""
        try:
            # Use base class validation
            image_bytes, mime_type = validate_image(image_path)

            # For data URLs, extract the base64 data directly
            if image_path.startswith("data:"):
                # Extract base64 data from data URL
                _, data = image_path.split(",", 1)
                return {"inline_data": {"mime_type": mime_type, "data": data}}
            else:
                # For file paths, encode the bytes
                image_data = base64.b64encode(image_bytes).decode()
                return {"inline_data": {"mime_type": mime_type, "data": image_data}}

        except ValueError as e:
            logger.warning(str(e))
            return None
        except Exception as e:
            logger.error(f"Error processing image {image_path}: {e}")
            return None

    def get_preferred_model(self, category: "ToolModelCategory", allowed_models: list[str]) -> Optional[str]:
        """Get Gemini's preferred model for a given category from allowed models.

        Args:
            category: The tool category requiring a model
            allowed_models: Pre-filtered list of models allowed by restrictions

        Returns:
            Preferred model name or None
        """
        from tools.models import ToolModelCategory

        if not allowed_models:
            return None

        capability_map = self.get_all_model_capabilities()

        # Restrict candidates to canonical model names. allowed_models may include aliases
        # (list_models defaults to include_aliases=True); aliases must not be returned as picks nor
        # skew the lexical ordering used by the default selector.
        canonical_allowed = [m for m in allowed_models if m in capability_map]
        if canonical_allowed:
            allowed_models = canonical_allowed

        # Helper to find best model from candidates.
        # With DYNAMIC_MODEL_SELECTION enabled, pick the highest-scored candidate: intelligence_score,
        # then the raw AA Index value, then the effective capability rank, then the name. The 1-20
        # scale saturates at 20 (AA 49+), and the effective rank adds points such as the output limit,
        # so without the AA value a weaker model (Gemini 4 Hydrogen, AA 51) could beat a stronger one
        # (Gemini 4 Carbon, AA 60). This matches the Anthropic and ChatGPT providers. The default
        # (upstream) behaviour is plain reverse-alphabetical ordering.
        def find_best(candidates: list[str]) -> Optional[str]:
            """Return best model from candidates."""
            if not candidates:
                return None

            from config import dynamic_model_selection_enabled

            if dynamic_model_selection_enabled():

                def rank(model_name: str) -> tuple:
                    caps = capability_map.get(model_name)
                    if not caps:
                        return (0, -1.0, 0, model_name)
                    aa_index = caps.aa_index if caps.aa_index is not None else -1.0
                    return (caps.intelligence_score, aa_index, caps.get_effective_capability_rank(), model_name)

                return max(candidates, key=rank)

            return sorted(candidates, reverse=True)[0]

        if category == ToolModelCategory.EXTENDED_REASONING:
            from config import dynamic_model_selection_enabled

            if dynamic_model_selection_enabled():
                # Under the flag, rank decides among all thinking models, so a flagship whose name
                # does not contain "pro" (for example gemini-4-argon) can still win.
                ranked_thinking = [
                    m for m in allowed_models if m in capability_map and capability_map[m].supports_extended_thinking
                ]
                if ranked_thinking:
                    return find_best(ranked_thinking)

            # For extended reasoning, prefer models with thinking support
            # First try Pro models that support thinking
            pro_thinking = [
                m
                for m in allowed_models
                if "pro" in m and m in capability_map and capability_map[m].supports_extended_thinking
            ]
            if pro_thinking:
                return find_best(pro_thinking)

            # Then any model that supports thinking
            any_thinking = [
                m for m in allowed_models if m in capability_map and capability_map[m].supports_extended_thinking
            ]
            if any_thinking:
                return find_best(any_thinking)

            # Finally, just prefer Pro models even without thinking
            pro_models = [m for m in allowed_models if "pro" in m]
            if pro_models:
                return find_best(pro_models)

        elif category == ToolModelCategory.FAST_RESPONSE:
            # Prefer Flash models for speed
            flash_models = [m for m in allowed_models if "flash" in m]
            if flash_models:
                return find_best(flash_models)

        # Default for BALANCED or as fallback
        # Prefer Flash for balanced use, then Pro, then anything
        flash_models = [m for m in allowed_models if "flash" in m]
        if flash_models:
            return find_best(flash_models)

        pro_models = [m for m in allowed_models if "pro" in m]
        if pro_models:
            return find_best(pro_models)

        # Ultimate fallback to best available model
        return find_best(allowed_models)


# Load registry data at import time for registry consumers
GeminiModelProvider._ensure_registry()
