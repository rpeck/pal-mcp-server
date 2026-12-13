"""
A fake `codex`, `gemini`, `claude` and `agy` on PATH for clink tests (issues #52 and #51): no live or paid CLI calls.

Each run appends one JSON line to the log: the argv after the program name, the process folder and the stdin text.
The fake prints what the real CLI prints in clink's output mode:

- `codex exec --json`: JSONL events, starting with a `thread.started` event. A new session gets a new id
  (FAKE_CODEX_NEW_SESSION, else a random one); `codex exec ... resume <id> -` keeps the id, or answers in the
  session FAKE_CODEX_RESUMED_AS. A resume of an id in FAKE_CODEX_MISSING_SESSIONS fails before any event, as Codex
  0.164.0 does when it finds no rollout for the id: an error on stderr and exit status 1. With
  FAKE_CODEX_FAIL_AFTER_START set, a run starts its session and then fails with no answer. With
  FAKE_CODEX_SLEEP_SECONDS set, a run starts its session and then waits that many seconds before it answers.
- `gemini -o json` and `claude --output-format json`: one JSON object.
- `agy -p <prompt> --output-format json`: one JSON envelope. A new conversation gets a new id
  (FAKE_AGY_NEW_CONVERSATION, else a random one); `--conversation <id>` keeps the id. A resume of an id in
  FAKE_AGY_MISSING_CONVERSATIONS fails before the turn starts: an ERROR envelope with no turn, an error on stderr and
  exit status 1. A `--model` in FAKE_AGY_UNKNOWN_MODELS fails the same way. With FAKE_AGY_FAIL_EXIT_STATUS set, a
  run starts its turn and then fails with that exit status and an ERROR envelope. With FAKE_AGY_SLEEP_SECONDS set, a
  run waits that many seconds before it answers.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

FAKE_REPLY = "FAKE_CLI_REPLY_MARK"

_SCRIPT = r"""
import json
import os
import sys
import time
import uuid

program = os.path.basename(sys.argv[0])
argv = sys.argv[1:]
stdin_text = sys.stdin.read()
with open(os.environ["FAKE_CLI_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"program": program, "argv": argv, "cwd": os.getcwd(), "stdin": stdin_text}) + "\n")

reply = "FAKE_CLI_REPLY_MARK"
if program == "codex":
    if "resume" in argv:
        session_id = argv[argv.index("resume") + 1]
        if session_id in os.environ.get("FAKE_CODEX_MISSING_SESSIONS", "").split(","):
            sys.stderr.write(f"Error: thread/resume failed: no rollout found for thread id {session_id}\n")
            sys.exit(1)
        session_id = os.environ.get("FAKE_CODEX_RESUMED_AS") or session_id
    else:
        session_id = os.environ.get("FAKE_CODEX_NEW_SESSION") or str(uuid.uuid4())
    if os.environ.get("FAKE_CODEX_SLEEP_SECONDS"):
        print(json.dumps({"type": "thread.started", "thread_id": session_id}), flush=True)
        time.sleep(float(os.environ["FAKE_CODEX_SLEEP_SECONDS"]))
    if os.environ.get("FAKE_CODEX_FAIL_AFTER_START"):
        print(json.dumps({"type": "thread.started", "thread_id": session_id}))
        sys.stderr.write("Error: the turn failed\n")
        sys.exit(1)
    events = [
        {"type": "thread.started", "thread_id": session_id},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": reply}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 5}},
    ]
    for event in events:
        print(json.dumps(event))
elif program == "agy":
    def option(flag):
        return argv[argv.index(flag) + 1] if flag in argv else None

    def envelope(status, conversation_id, num_turns, **fields):
        fields = {"conversation_id": conversation_id, "status": status, "duration_seconds": 0.5, **fields}
        print(json.dumps({**fields, "num_turns": num_turns}))

    conversation_id = option("--conversation")
    model = option("--model")
    if model and model in os.environ.get("FAKE_AGY_UNKNOWN_MODELS", "").split(","):
        sys.stderr.write(f"Error: unknown model {model}\n")
        envelope("ERROR", "", 0, error=f"unknown model: {model}")
        sys.exit(1)
    if conversation_id and conversation_id in os.environ.get("FAKE_AGY_MISSING_CONVERSATIONS", "").split(","):
        sys.stderr.write(f"Error: conversation {conversation_id} not found\n")
        envelope("ERROR", "", 0, error=f"conversation {conversation_id} not found")
        sys.exit(1)
    num_turns = 2 if conversation_id else 1
    conversation_id = conversation_id or os.environ.get("FAKE_AGY_NEW_CONVERSATION") or str(uuid.uuid4())
    if os.environ.get("FAKE_AGY_FAIL_EXIT_STATUS"):
        sys.stderr.write("Error: the turn failed\n")
        envelope("ERROR", conversation_id, num_turns, error="the turn failed")
        sys.exit(int(os.environ["FAKE_AGY_FAIL_EXIT_STATUS"]))
    if os.environ.get("FAKE_AGY_SLEEP_SECONDS"):
        time.sleep(float(os.environ["FAKE_AGY_SLEEP_SECONDS"]))
    usage = {"input_tokens": 10, "output_tokens": 5, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 15}
    envelope("SUCCESS", conversation_id, num_turns, response=reply, usage=usage)
elif program == "gemini":
    print(json.dumps({"response": reply, "stats": {}}))
else:
    print(json.dumps({"type": "result", "result": reply, "is_error": False}))
"""


@dataclass
class FakeCLI:
    """The fake CLIs of one test and the runs they logged."""

    log_path: Path

    def runs(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line]

    def last_run(self) -> dict:
        runs = self.runs()
        assert runs, "the fake CLI did not run"
        return runs[-1]


def install_fake_cli(tmp_path: Path, monkeypatch) -> FakeCLI:
    """Put a fake codex, gemini, claude and agy first on PATH, logging to a file in tmp_path."""
    bin_dir = tmp_path / "fake-cli-bin"
    bin_dir.mkdir()
    for name in ("codex", "gemini", "claude", "agy"):
        path = bin_dir / name
        path.write_text(f"#!{sys.executable}\n{_SCRIPT}", encoding="utf-8")
        path.chmod(0o755)
    log_path = tmp_path / "fake-cli-log.jsonl"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_CLI_LOG", str(log_path))
    for name in (
        "FAKE_CODEX_NEW_SESSION",
        "FAKE_CODEX_RESUMED_AS",
        "FAKE_CODEX_MISSING_SESSIONS",
        "FAKE_CODEX_FAIL_AFTER_START",
        "FAKE_CODEX_SLEEP_SECONDS",
        "FAKE_AGY_NEW_CONVERSATION",
        "FAKE_AGY_MISSING_CONVERSATIONS",
        "FAKE_AGY_UNKNOWN_MODELS",
        "FAKE_AGY_FAIL_EXIT_STATUS",
        "FAKE_AGY_SLEEP_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    return FakeCLI(log_path=log_path)
