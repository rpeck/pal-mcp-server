"""Parser for the JSON envelope of the Antigravity CLI: `agy -p <prompt> --output-format json` (issue #51)."""

from __future__ import annotations

import json
from typing import Any

from .base import BaseParser, ParsedCLIResponse, ParserError

SUCCESS = "SUCCESS"


def agy_envelope(stdout: str) -> dict[str, Any] | None:
    """
    The JSON envelope that agy prints at the end of a run, or None if stdout has none.

    agy prints only the envelope on stdout. If another line comes first, the last line that is a JSON object is
    the envelope.
    """
    text = (stdout or "").strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
        for line in reversed(text.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            break
    return payload if isinstance(payload, dict) else None


def agy_error_text(envelope: dict[str, Any] | None) -> str:
    """The status and the error message of an envelope, for an error message."""
    if not envelope:
        return ""
    status = envelope.get("status") or "unknown"
    error = envelope.get("error")
    return f"status {status}: {error.strip()}" if isinstance(error, str) and error.strip() else f"status {status}"


class AgyJSONParser(BaseParser):
    """Parse stdout of `agy -p <prompt> --output-format json`."""

    name = "agy_json"

    def parse(self, stdout: str, stderr: str) -> ParsedCLIResponse:
        envelope = agy_envelope(stdout)
        if envelope is None:
            raise ParserError("agy did not print a JSON envelope (--output-format json)")
        status = envelope.get("status")
        if status != SUCCESS:
            # Any other status is an error, also with exit status 0
            raise ParserError(f"agy ended with {agy_error_text(envelope)}")

        metadata: dict[str, Any] = {"agy_status": status}
        conversation_id = envelope.get("conversation_id")
        if isinstance(conversation_id, str) and conversation_id:
            # The conversation that `agy --conversation <id>` resumes. The tool reads it as session_id.
            metadata["conversation_id"] = conversation_id
            metadata["session_id"] = conversation_id
        for key in ("num_turns", "usage", "structured_output"):
            if envelope.get(key) is not None:
                metadata[key] = envelope[key]
        if envelope.get("duration_seconds") is not None:
            # Not `duration_seconds`: the tool reports its own time under that key
            metadata["agy_duration_seconds"] = envelope["duration_seconds"]
        if stderr and stderr.strip():
            metadata["stderr"] = stderr.strip()

        response = envelope.get("response")
        content = response.strip() if isinstance(response, str) else ""
        if not content:
            metadata["empty_response"] = True
            content = "agy finished with status SUCCESS and gave no text response."
        return ParsedCLIResponse(content=content, metadata=metadata)
