"""
Tests for the main server functionality
"""

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

import server
from server import handle_call_tool
from tools.shared.exceptions import ToolExecutionError


def test_unit_tests_write_server_logs_to_a_temporary_directory():
    """conftest.py sets PAL_TEST_LOG_DIR; every log file that server.py opens must be there, not in logs/."""
    test_log_dir = Path(os.environ["PAL_TEST_LOG_DIR"]).resolve()
    handlers = [
        handler
        for logger in (logging.getLogger(), logging.getLogger("mcp_activity"))
        for handler in logger.handlers
        if isinstance(handler, RotatingFileHandler)
    ]

    assert handlers
    for handler in handlers:
        assert Path(handler.baseFilename).resolve().parent == test_log_dir


class TestServerTools:
    """Test server tool handling"""

    @pytest.mark.asyncio
    async def test_handle_call_tool_unknown(self):
        """An unknown tool fails (isError) and names the tools that exist."""
        with pytest.raises(ToolExecutionError) as raised:
            await handle_call_tool("unknown_tool", {})
        content = json.loads(raised.value.payload)["content"]
        assert "Unknown tool 'unknown_tool'. Nothing ran. Call one of these tools:" in content
        assert "chat" in content

    @pytest.mark.asyncio
    async def test_unknown_continuation_id_gives_continuation_not_found(self, tmp_path, monkeypatch):
        """An unknown thread fails with a status and metadata that an agent can act on (issue #57)."""
        monkeypatch.setattr("utils.conversation_memory.CONVERSATION_TIMEOUT_HOURS", 7)
        thread_id = "00000000-0000-4000-8000-000000000000"

        with pytest.raises(ToolExecutionError) as raised:
            await handle_call_tool(
                "chat",
                {
                    "prompt": "Continue",
                    "continuation_id": thread_id,
                    "working_directory_absolute_path": str(tmp_path),
                    "model": "gemini-2.5-flash",
                },
            )

        payload = json.loads(raised.value.payload)
        assert payload["status"] == "continuation_not_found"
        assert f"Conversation thread '{thread_id}' was not found or has expired" in payload["content"]
        assert "more than 7 hour(s)" in payload["content"]
        assert "3 hour" not in payload["content"]
        assert "without the continuation_id parameter" in payload["content"]
        metadata = payload["metadata"]
        assert metadata["continuation_id"] == thread_id
        assert metadata["conversation_timeout_hours"] == 7
        assert metadata["recovery"] == "resend_without_continuation_id"
        assert metadata["server_started_at"] == server.SERVER_STARTED_AT
        started_at = datetime.fromisoformat(metadata["server_started_at"])
        assert started_at.utcoffset() == timedelta(0)
        assert started_at <= datetime.now(timezone.utc)

    @pytest.mark.asyncio
    async def test_handle_chat(self, tmp_path):
        """Test chat functionality using real integration testing"""
        import importlib
        import os

        # Set test environment
        os.environ["PYTEST_CURRENT_TEST"] = "test"

        # Save original environment
        original_env = {
            "OPENAI_API_KEY": os.environ.get("OPENAI_API_KEY"),
            "DEFAULT_MODEL": os.environ.get("DEFAULT_MODEL"),
        }

        try:
            # Set up environment for real provider resolution
            os.environ["OPENAI_API_KEY"] = "sk-test-key-server-chat-test-not-real"
            os.environ["DEFAULT_MODEL"] = "o3-mini"

            # Clear other provider keys to isolate to OpenAI
            for key in ["GEMINI_API_KEY", "XAI_API_KEY", "OPENROUTER_API_KEY"]:
                os.environ.pop(key, None)

            # Reload config and clear registry
            import config

            importlib.reload(config)
            from providers.registry import ModelProviderRegistry

            ModelProviderRegistry._instance = None

            # Test with real provider resolution
            try:
                result = await handle_call_tool(
                    "chat",
                    {"prompt": "Hello Gemini", "model": "o3-mini", "working_directory_absolute_path": str(tmp_path)},
                )

                # If we get here, check the response format
                assert len(result) == 1
                # Parse JSON response
                import json

                response_data = json.loads(result[0].text)
                assert "status" in response_data

            except Exception as e:
                # Expected: API call will fail with fake key
                error_msg = str(e)
                # Should NOT be a mock-related error
                assert "MagicMock" not in error_msg
                assert "'<' not supported between instances" not in error_msg

                # Should be a real provider error
                assert any(
                    phrase in error_msg
                    for phrase in ["API", "key", "authentication", "provider", "network", "connection"]
                )

        finally:
            # Restore environment
            for key, value in original_env.items():
                if value is not None:
                    os.environ[key] = value
                else:
                    os.environ.pop(key, None)

            # Reload config and clear registry
            importlib.reload(config)
            ModelProviderRegistry._instance = None

    @pytest.mark.asyncio
    async def test_handle_version(self):
        """Test getting version info"""
        result = await handle_call_tool("version", {})
        assert len(result) == 1

        response = result[0].text
        # Parse the JSON response
        import json

        data = json.loads(response)
        assert data["status"] == "success"
        content = data["content"]

        # Check for expected content in the markdown output
        assert "# PAL MCP Server Version" in content
        assert "## Server Information" in content
        assert "## Configuration" in content
        assert "Current Version" in content
