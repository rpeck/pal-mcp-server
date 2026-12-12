"""Map PAL's ``thinking_mode`` to the reasoning-effort level a model accepts.

Tools pass a ``thinking_mode`` (minimal, low, medium, high, max). Providers whose API takes an explicit
effort send the mapped level, clamped to the levels the model declares in ``effort_levels``. A model
without ``effort_levels`` gets no effort parameter, so its request is unchanged.
"""

import copy
from typing import Optional

# Every effort name a provider uses, from least to most reasoning.
EFFORT_ORDER: tuple[str, ...] = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

# The effort sent when a call carries no thinking_mode. It matches the tools' default thinking_mode.
DEFAULT_EFFORT = "medium"


def resolve_reasoning_effort(thinking_mode: Optional[str], capabilities) -> Optional[str]:
    """Return the effort level to send, or None when the model declares no effort levels.

    The requested level is the thinking_mode itself (or DEFAULT_EFFORT when it is absent or unknown).
    If the model does not accept that level, use the highest accepted level below it, or else the
    lowest accepted level. For example, ``max`` becomes ``xhigh`` on a model that stops at ``xhigh``,
    and ``minimal`` becomes ``low`` on a model that starts at ``low``.
    """
    levels = [level for level in (getattr(capabilities, "effort_levels", None) or []) if level in EFFORT_ORDER]
    if not levels:
        return None

    requested = thinking_mode if thinking_mode in EFFORT_ORDER else DEFAULT_EFFORT
    if requested in levels:
        return requested

    rank = EFFORT_ORDER.index
    ordered = sorted(levels, key=rank)
    below = [level for level in ordered if rank(level) < rank(requested)]
    return below[-1] if below else ordered[0]


def _merge_into(target: dict, extra: dict) -> None:
    """Merge ``extra`` into ``target``; nested dicts merge key by key."""
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge_into(target[key], value)
        else:
            target[key] = value


def merge_extra_body(params: dict, extra: dict) -> None:
    """Merge ``extra`` into ``params["extra_body"]`` (the OpenAI SDK sends it as part of the JSON body)."""
    body = params.get("extra_body")
    if not isinstance(body, dict):
        body = {}
    _merge_into(body, copy.deepcopy(extra))
    params["extra_body"] = body


def effort_request_fields(effort: str, capabilities) -> dict:
    """Return the request-body fields that carry ``effort`` on this route, as one nested dict.

    The route's capabilities say where the effort goes and how it is spelled:

    - ``thinking_off_params``: sent instead of the effort when ``effort`` is "none" (an API that turns
      thinking off with its own switch).
    - ``effort_param``: "reasoning_effort" (top level), a dotted path (nested fields), or "" (send nothing).
    - ``effort_wire_values``: the API's name for a PAL level, when it differs.
    """
    off = getattr(capabilities, "thinking_off_params", None)
    if effort == "none" and isinstance(off, dict) and off:
        return copy.deepcopy(off)

    path = getattr(capabilities, "effort_param", "reasoning_effort")
    if not isinstance(path, str):
        path = "reasoning_effort"
    if not path:
        return {}

    wire_values = getattr(capabilities, "effort_wire_values", None)
    wire = wire_values.get(effort, effort) if isinstance(wire_values, dict) else effort

    fields: dict = {}
    cursor = fields
    keys = path.split(".")
    for key in keys[:-1]:
        cursor = cursor.setdefault(key, {})
    cursor[keys[-1]] = wire
    return fields


def apply_reasoning_effort(params: dict, effort: str, capabilities) -> None:
    """Put the effort into Chat Completions ``params`` the way this route expects it.

    The top-level ``reasoning_effort`` field is a named OpenAI SDK argument. Every other field goes into
    ``extra_body``, because the SDK rejects unknown keyword arguments.
    """
    fields = effort_request_fields(effort, capabilities)
    if not fields:
        return
    if "reasoning_effort" in fields and not isinstance(fields["reasoning_effort"], dict):
        params["reasoning_effort"] = fields.pop("reasoning_effort")
    if fields:
        merge_extra_body(params, fields)
