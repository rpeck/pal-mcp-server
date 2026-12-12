#!/usr/bin/env python3
"""Synthetic smoke test of one PAL route, through PAL's own provider code. Prints sanitized JSON.

    python scripts/route_smoke.py MODEL [--checks text,effort,image,tools,unreachable,drop,auth]
                                        [--topology same-host|lan] [--max-output-tokens 4096]

MODEL is any name PAL accepts (an alias, an OpenRouter ID, or an endpoint-profile name such as
``mac-ollama/qwen4:35b-a3b``). The script calls ``server.configure_providers()``, so the route, the credential
and the request shape are the ones that a PAL tool call uses. Only fixed synthetic prompts are sent.

The output never contains a URL, host name, address or credential: endpoint hosts are replaced with
``<endpoint-host>``. Paste it into an issue as evidence. It shows what was tested, what passed and what failed;
a check that does not apply to the route is reported as "skipped" with the reason.

Checks:
- text: one short answer (streamed when the endpoint profile streams).
- effort: one call per declared effort level; reports output and reasoning size per level.
- image: a generated 64x64 red PNG; the answer must name the color.
- tools (endpoint profiles): a direct Chat Completions request with one tool; reports whether the server returned
  a structured tool call.
- unreachable (endpoint profiles): the same endpoint on a closed port; reports how long PAL takes to fail.
- drop (endpoint profiles with streaming): a local proxy that cuts the connection after the first response
  bytes; reports the error and how long PAL takes to fail.
- auth (endpoint profiles with an auth env): the same endpoint with a wrong credential.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PROMPT = "Reply with exactly one word: pong"
IMAGE_PROMPT = "What is the main color of this image? Answer with one lowercase word."


def _png(path: Path, rgb=(220, 20, 20), size=64) -> None:
    raw = b"".join(b"\x00" + bytes(rgb) * size for _ in range(size))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    )


class Sanitizer:
    def __init__(self) -> None:
        self.hosts: set[str] = set()

    def add_url(self, url) -> None:
        if url:
            parsed = urlparse(url)
            if parsed.hostname:
                self.hosts.add(parsed.hostname)
            if parsed.netloc:
                self.hosts.add(parsed.netloc)

    def __call__(self, value):
        if isinstance(value, str):
            for host in sorted(self.hosts, key=len, reverse=True):
                value = value.replace(host, "<endpoint-host>")
            return value.replace(str(Path.home()), "~")
        if isinstance(value, dict):
            return {k: self(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self(v) for v in value]
        return value


def _call(provider, model, **kwargs):
    start = time.monotonic()
    try:
        response = provider.generate_content(prompt=kwargs.pop("prompt", PROMPT), model_name=model, **kwargs)
    except Exception as exc:  # noqa: BLE001 - the smoke test reports every failure
        return {"ok": False, "seconds": round(time.monotonic() - start, 2), "error": f"{type(exc).__name__}: {exc}"}
    meta = response.metadata or {}
    return {
        "ok": True,
        "seconds": round(time.monotonic() - start, 2),
        "answer": (response.content or "")[:120],
        "finish_reason": meta.get("finish_reason"),
        "streamed": bool(meta.get("streamed")),
        "reasoning_chars": meta.get("reasoning_chars", 0),
        "reasoning_effort_sent": meta.get("reasoning_effort"),
        "usage": response.usage,
        "served_model": meta.get("model"),
    }


class _DropProxy(threading.Thread):
    """TCP proxy on 127.0.0.1 that forwards to the endpoint and closes both sides after the first response bytes."""

    def __init__(self, target_host: str, target_port: int, drop_after: int = 1200) -> None:
        super().__init__(daemon=True)
        self.target = (target_host, target_port)
        self.drop_after = drop_after
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]

    def run(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        upstream = socket.create_connection(self.target, timeout=30)

        def pump_up():
            try:
                while data := client.recv(65536):
                    upstream.sendall(data)
            except OSError:
                pass

        threading.Thread(target=pump_up, daemon=True).start()
        sent = 0
        try:
            while data := upstream.recv(4096):
                client.sendall(data)
                sent += len(data)
                if sent >= self.drop_after:
                    break
        except OSError:
            pass
        for sock in (client, upstream):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def close(self) -> None:
        self.server.close()


def _endpoint_variant(provider, model: str, **changes):
    """A one-off EndpointProfilesProvider whose endpoint for MODEL has CHANGES (for the failure checks)."""
    from providers.endpoints import EndpointProfilesProvider

    registry = copy.deepcopy(provider.registry)
    endpoint = registry.endpoint_for(model)
    for key, value in changes.items():
        setattr(endpoint, key, value)
    return EndpointProfilesProvider(registry=registry)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model")
    parser.add_argument("--checks", default="text,effort,image")
    parser.add_argument("--topology", default=None, help="same-host or lan (recorded in the output)")
    parser.add_argument("--max-output-tokens", type=int, default=4096)
    parser.add_argument("--thinking-mode", default="low", help="thinking_mode for the text, image and tool checks")
    args = parser.parse_args()
    checks = [c.strip() for c in args.checks.split(",") if c.strip()]

    os.environ.setdefault("LOG_LEVEL", "WARNING")
    import logging

    logging.disable(logging.CRITICAL)
    import server
    from providers.registry import ModelProviderRegistry
    from providers.shared import ProviderType

    server.configure_providers()
    provider = ModelProviderRegistry.get_provider_for_model(args.model)
    if provider is None:
        print(json.dumps({"model": args.model, "error": "no configured provider accepts this model"}, indent=2))
        return 2

    sanitize = Sanitizer()
    caps = provider.get_capabilities(args.model)
    result = {
        "model": caps.model_name,
        "requested": args.model,
        "provider": provider.get_provider_type().value,
        "date": time.strftime("%Y-%m-%d"),
        "topology": args.topology,
        "checks": {},
    }
    endpoint = None
    if provider.get_provider_type() == ProviderType.ENDPOINTS:
        route = provider.registry.route(args.model)
        endpoint = provider.registry.endpoint_for(args.model)
        sanitize.add_url(endpoint.base_url)
        result.update(
            endpoint=endpoint.name,
            engine=endpoint.engine,
            served_id=route.served_id,
            family=route.family,
            quantization=route.quantization,
            runtime=route.runtime,
            stream=endpoint.stream,
            context_window=caps.context_window,
            max_output_tokens=caps.max_output_tokens,
        )

    common = {"max_output_tokens": args.max_output_tokens, "temperature": 0.3}

    for check in checks:
        if check == "text":
            result["checks"]["text"] = _call(provider, args.model, thinking_mode=args.thinking_mode, **common)
        elif check == "effort":
            levels = list(caps.effort_levels or [])
            if not levels:
                result["checks"]["effort"] = {"skipped": "the route declares no effort_levels"}
                continue
            result["checks"]["effort"] = {
                level: _call(provider, args.model, thinking_mode=level, **common) for level in levels
            }
        elif check == "image":
            if not caps.supports_images:
                result["checks"]["image"] = {"skipped": "the route declares no image input"}
                continue
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "red.png"
                _png(path)
                outcome = _call(
                    provider,
                    args.model,
                    prompt=IMAGE_PROMPT,
                    images=[str(path)],
                    thinking_mode=args.thinking_mode,
                    **common,
                )
            outcome["names_red"] = outcome.get("ok", False) and "red" in (outcome.get("answer") or "").lower()
            result["checks"]["image"] = outcome
        elif check == "tools":
            if endpoint is None or endpoint.transport != "openai":
                result["checks"]["tools"] = {
                    "skipped": "direct tool probe applies to OpenAI-compatible endpoint profiles"
                }
                continue
            result["checks"]["tools"] = _tool_probe(provider, endpoint, result["served_id"], args)
        elif check == "unreachable":
            if endpoint is None or not endpoint.base_url:
                result["checks"]["unreachable"] = {"skipped": "applies to HTTP endpoint profiles"}
                continue
            parsed = urlparse(endpoint.base_url)
            closed = socket.socket()
            closed.bind(("127.0.0.1", 0))
            port = closed.getsockname()[1]
            closed.close()
            host = parsed.hostname if parsed.hostname not in ("localhost",) else "127.0.0.1"
            bad_url = endpoint.base_url.replace(parsed.netloc, f"{host}:{port}")
            sanitize.add_url(bad_url)
            variant = _endpoint_variant(provider, args.model, base_url=bad_url)
            result["checks"]["unreachable"] = _call(variant, args.model, thinking_mode=args.thinking_mode, **common)
        elif check == "drop":
            if endpoint is None or not endpoint.base_url or not endpoint.stream:
                result["checks"]["drop"] = {"skipped": "applies to streaming HTTP endpoint profiles"}
                continue
            parsed = urlparse(endpoint.base_url)
            proxy = _DropProxy(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
            proxy.start()
            if parsed.scheme == "https":
                result["checks"]["drop"] = {"skipped": "the drop proxy forwards plain HTTP only"}
                proxy.close()
                continue
            variant = _endpoint_variant(
                provider, args.model, base_url=endpoint.base_url.replace(parsed.netloc, f"127.0.0.1:{proxy.port}")
            )
            result["checks"]["drop"] = _call(
                variant,
                args.model,
                prompt="Count from 1 to 200, one number per line.",
                thinking_mode="none" if "none" in (caps.effort_levels or []) else args.thinking_mode,
                **common,
            )
            proxy.close()
        elif check == "auth":
            if endpoint is None or endpoint.auth.type not in ("bearer", "api-key"):
                result["checks"]["auth"] = {"skipped": "the endpoint profile has no key-based auth"}
                continue
            from providers.registries.endpoints import EndpointAuth

            os.environ["PAL_SMOKE_WRONG_KEY"] = "wrong-key-for-smoke-test"
            variant = _endpoint_variant(
                provider,
                args.model,
                auth=EndpointAuth(type=endpoint.auth.type, env="PAL_SMOKE_WRONG_KEY", header=endpoint.auth.header),
            )
            result["checks"]["auth"] = _call(variant, args.model, thinking_mode=args.thinking_mode, **common)
        else:
            result["checks"][check] = {"skipped": "unknown check"}

    print(json.dumps(sanitize(result), indent=2, default=str))
    return 0


def _tool_probe(provider, endpoint, served_id, args) -> dict:
    """Send one Chat Completions request with a tool through the endpoint's own client (auth and timeouts)."""
    client_owner = provider._client_for(endpoint)
    tools = [
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Get the current weather for a city.",
                "parameters": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                    "required": ["city"],
                },
            },
        }
    ]
    start = time.monotonic()
    try:
        response = client_owner.client.chat.completions.create(
            model=served_id,
            messages=[{"role": "user", "content": "What is the weather in Paris? Use the tool."}],
            tools=tools,
            max_tokens=args.max_output_tokens,
            stream=False,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "seconds": round(time.monotonic() - start, 2), "error": f"{type(exc).__name__}: {exc}"}
    choice = response.choices[0]
    calls = choice.message.tool_calls or []
    return {
        "ok": True,
        "seconds": round(time.monotonic() - start, 2),
        "finish_reason": choice.finish_reason,
        "tool_calls": [{"name": c.function.name, "arguments": c.function.arguments} for c in calls],
        "structured": bool(calls),
    }


if __name__ == "__main__":
    sys.exit(main())
