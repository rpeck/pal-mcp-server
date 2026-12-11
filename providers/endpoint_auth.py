"""Authentication for endpoint profiles, as ``httpx.Auth`` objects (one per endpoint).

Each endpoint reads its secret from the environment variable that its own profile names, at request time, so
one endpoint never sees the credential of another. Secrets are never logged.
"""

from __future__ import annotations

from typing import Callable

import httpx

from utils.env import get_env


class EndpointAuthError(RuntimeError):
    """The credential for an endpoint is missing. The message names the variable, never its value."""


class _HeaderAuth(httpx.Auth):
    """Set one header from a callable on every request, and drop the OpenAI SDK's placeholder bearer."""

    def __init__(self, header: str | None, value: Callable[[], str] | None) -> None:
        self._header = header
        self._value = value

    def auth_flow(self, request: httpx.Request):
        # The OpenAI SDK always sends "Authorization: Bearer <api_key>". The endpoint client passes a
        # placeholder key, so remove that header first; then set the real credential, if there is one.
        request.headers.pop("Authorization", None)
        if self._header and self._value is not None:
            request.headers[self._header] = self._value()
        yield request


def _secret_from_env(env_var: str, endpoint_name: str) -> Callable[[], str]:
    def read() -> str:
        value = (get_env(env_var) or "").strip()
        if not value:
            raise EndpointAuthError(
                f"Endpoint '{endpoint_name}' needs the credential in the environment variable {env_var}, "
                "which is not set."
            )
        return value

    return read


def build_endpoint_auth(endpoint) -> httpx.Auth:
    """Return the httpx.Auth for an EndpointConfig with an OpenAI-compatible transport."""
    auth = endpoint.auth
    if auth.type == "none":
        return _HeaderAuth(None, None)
    if auth.type == "bearer":
        secret = _secret_from_env(auth.env, endpoint.name)
        return _HeaderAuth("Authorization", lambda: f"Bearer {secret()}")
    if auth.type == "api-key":
        return _HeaderAuth(auth.header or "api-key", _secret_from_env(auth.env, endpoint.name))
    if auth.type == "entra":
        from .azure_entra import build_entra_token_provider

        token = build_entra_token_provider(
            label=f"Endpoint '{endpoint.name}'", endpoint=endpoint.base_url, scope=auth.scope
        )
        return _HeaderAuth("Authorization", lambda: f"Bearer {token()}")
    raise EndpointAuthError(f"Endpoint '{endpoint.name}': auth type '{auth.type}' does not apply to an HTTP endpoint")
