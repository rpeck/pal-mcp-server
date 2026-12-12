"""
Tests for the SQLite thread store (issue #56).

The store keeps conversation threads in a file that all PAL processes of the user share. These tests check that a
second store instance and a second process read the same thread, that a thread survives close and reopen, the expiry,
the file and folder modes, that two writers keep the user-then-answer order of #49, the size cap, that secrets do not
reach the disk, and that the default memory store does not change.
"""

import json
import logging
import os
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from utils import storage_backend
from utils.conversation_memory import (
    CONVERSATION_TIMEOUT_SECONDS,
    ThreadContext,
    add_turn,
    create_thread,
    get_thread,
    thread_transaction,
)
from utils.storage_backend import InMemoryStorage, SQLiteStorage, get_storage_backend

PROJECT_ROOT = Path(__file__).resolve().parent.parent

READER_SCRIPT = """
import sys

sys.path.insert(0, sys.argv[1])
from utils.conversation_memory import get_thread

thread = get_thread(sys.argv[2])
print(thread.model_dump_json() if thread else "null")
"""

WRITER_SCRIPT = """
import sys
import time

sys.path.insert(0, sys.argv[1])
from utils.conversation_memory import add_turn, thread_transaction

thread_id, name, count = sys.argv[2], sys.argv[3], int(sys.argv[4])
for index in range(count):
    with thread_transaction():
        assert add_turn(thread_id, "user", f"{name}-{index}")
        time.sleep(0.005)
        assert add_turn(thread_id, "assistant", f"{name}-{index}")
"""

CLINK_METADATA = {
    "clink": {
        "cli_name": "codex",
        "role": "default",
        "working_dir": "/repo",
        "session_id": "0199a1b2-codex-session",
        "session_resumed": False,
        "session_fallback": False,
    }
}


def _store_path(tmp_path: Path) -> Path:
    return tmp_path / "pal" / "threads.sqlite3"


@pytest.fixture
def sqlite_store(tmp_path, monkeypatch):
    """A SQLite store in a temporary folder, used as PAL's storage backend."""
    store = SQLiteStorage(_store_path(tmp_path))
    monkeypatch.setattr(storage_backend, "_storage_instance", store)
    yield store
    store.close()


def _subprocess_env(path: Path) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "PAL_THREAD_STORE": "sqlite",
            "PAL_THREAD_STORE_PATH": str(path),
            "MAX_CONVERSATION_TURNS": "100",
        }
    )
    return env


def _run_script(tmp_path: Path, name: str, source: str, *args: str) -> subprocess.Popen:
    script = tmp_path / name
    script.write_text(source)
    return subprocess.Popen(
        [sys.executable, str(script), str(PROJECT_ROOT), *args],
        env=_subprocess_env(_store_path(tmp_path)),
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _finish(process: subprocess.Popen) -> str:
    stdout, stderr = process.communicate(timeout=120)
    assert process.returncode == 0, stderr
    return stdout


class TestSharedThreads:
    def test_second_instance_reads_same_thread(self, sqlite_store, tmp_path):
        thread_id = create_thread("chat", {"prompt": "Hello"})
        assert add_turn(thread_id, "user", "Question", files=[], tool_name="chat")
        assert add_turn(thread_id, "assistant", "Answer", tool_name="chat", model_metadata={"usage": {"total": 3}})

        second = SQLiteStorage(_store_path(tmp_path))
        try:
            thread = ThreadContext.model_validate_json(second.get(f"thread:{thread_id}"))
        finally:
            second.close()

        assert thread.model_dump() == get_thread(thread_id).model_dump()
        assert [turn.content for turn in thread.turns] == ["Question", "Answer"]
        assert thread.turns[1].model_metadata == {"usage": {"total": 3}}

    def test_second_process_reads_same_thread(self, sqlite_store, tmp_path):
        thread_id = create_thread("chat", {"prompt": "Hello"})
        assert add_turn(thread_id, "user", "Question")
        assert add_turn(thread_id, "assistant", "Answer", model_metadata=CLINK_METADATA)

        output = _finish(_run_script(tmp_path, "reader.py", READER_SCRIPT, thread_id))

        thread = ThreadContext.model_validate_json(output)
        assert thread.model_dump() == get_thread(thread_id).model_dump()
        assert thread.turns[1].model_metadata == CLINK_METADATA

    def test_thread_survives_close_and_reopen(self, sqlite_store, tmp_path, monkeypatch):
        thread_id = create_thread("chat", {"prompt": "Hello"})
        assert add_turn(thread_id, "user", "Question")
        before = get_thread(thread_id)
        sqlite_store.close()

        reopened = SQLiteStorage(_store_path(tmp_path))
        monkeypatch.setattr(storage_backend, "_storage_instance", reopened)
        try:
            assert get_thread(thread_id).model_dump() == before.model_dump()
        finally:
            reopened.close()

    def test_clink_session_id_survives_reopen(self, sqlite_store, tmp_path, monkeypatch):
        thread_id = create_thread("clink", {"prompt": "Review"})
        assert add_turn(thread_id, "user", "Review the diff", tool_name="clink")
        assert add_turn(thread_id, "assistant", "Looks good", tool_name="clink", model_metadata=CLINK_METADATA)
        sqlite_store.close()

        reopened = SQLiteStorage(_store_path(tmp_path))
        monkeypatch.setattr(storage_backend, "_storage_instance", reopened)
        try:
            last_turn = get_thread(thread_id).turns[-1]
        finally:
            reopened.close()

        # tools/clink.py reads the session that a follow-up resumes from these fields (issue #52)
        assert last_turn.tool_name == "clink"
        assert last_turn.model_metadata["clink"]["session_id"] == "0199a1b2-codex-session"


class TestExpiry:
    def test_thread_expires_after_conversation_timeout(self, sqlite_store, monkeypatch):
        thread_id = create_thread("chat", {"prompt": "Hello"})
        expires_at = sqlite_store._conn.execute("SELECT expires_at FROM threads").fetchone()[0]
        assert expires_at == pytest.approx(time.time() + CONVERSATION_TIMEOUT_SECONDS, abs=5)

        later = time.time() + CONVERSATION_TIMEOUT_SECONDS + 1
        monkeypatch.setattr(storage_backend.time, "time", lambda: later)

        assert get_thread(thread_id) is None
        assert not add_turn(thread_id, "user", "Too late")

    def test_write_removes_expired_rows(self, sqlite_store, monkeypatch):
        sqlite_store.setex("thread:old", 10, "{}")
        later = time.time() + 11
        monkeypatch.setattr(storage_backend.time, "time", lambda: later)

        sqlite_store.setex("thread:new", 10, "{}")

        keys = [row[0] for row in sqlite_store._conn.execute("SELECT key FROM threads")]
        assert keys == ["thread:new"]

    def test_open_removes_expired_rows(self, tmp_path, monkeypatch):
        store = SQLiteStorage(_store_path(tmp_path))
        store.setex("thread:old", 10, "{}")
        store.close()
        later = time.time() + 11
        monkeypatch.setattr(storage_backend.time, "time", lambda: later)

        reopened = SQLiteStorage(_store_path(tmp_path))
        try:
            assert reopened._conn.execute("SELECT COUNT(*) FROM threads").fetchone()[0] == 0
        finally:
            reopened.close()


class TestFileModes:
    def test_new_folder_is_0700_and_files_are_0600(self, sqlite_store, tmp_path):
        sqlite_store.setex("thread:a", 60, "{}")
        path = _store_path(tmp_path)

        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        for suffix in ("-wal", "-shm"):
            companion = path.with_name(path.name + suffix)
            assert companion.exists()
            assert stat.S_IMODE(companion.stat().st_mode) == 0o600

    def test_existing_open_file_becomes_0600(self, tmp_path):
        path = _store_path(tmp_path)
        path.parent.mkdir(mode=0o700)
        path.touch(mode=0o644)
        os.chmod(path, 0o644)

        store = SQLiteStorage(path)
        store.close()

        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def test_existing_open_folder_logs_warning(self, tmp_path, caplog):
        path = _store_path(tmp_path)
        path.parent.mkdir()
        os.chmod(path.parent, 0o755)

        with caplog.at_level(logging.WARNING, logger="utils.storage_backend"):
            SQLiteStorage(path).close()

        assert "open to other users" in caplog.text
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o755


class TestConcurrency:
    def test_two_writer_processes_keep_user_then_answer_order(self, sqlite_store, tmp_path):
        thread_id = create_thread("chat", {"prompt": "Hello"})
        count = 10

        writers = [
            _run_script(tmp_path, f"writer_{name}.py", WRITER_SCRIPT, thread_id, name, str(count)) for name in "ab"
        ]
        for writer in writers:
            _finish(writer)

        turns = get_thread(thread_id).turns
        assert len(turns) == 4 * count
        for user, answer in zip(turns[0::2], turns[1::2]):
            assert (user.role, answer.role) == ("user", "assistant")
            assert user.content == answer.content
        assert sorted(turn.content for turn in turns[0::2]) == sorted(f"{n}-{i}" for n in "ab" for i in range(count))

    def test_record_assistant_turn_stores_user_turn_first_in_one_transaction(self, sqlite_store):
        from tools.chat import ChatTool

        thread_id = create_thread("chat", {"prompt": "Hello"})
        tool = ChatTool()
        tool._pending_user_turn = ("Follow-up question", [])
        request = SimpleNamespace(absolute_file_paths=[], images=[])

        commits = []
        original_atomic = sqlite_store.atomic

        def counting_atomic():
            commits.append(sqlite_store._depth)
            return original_atomic()

        sqlite_store.atomic = counting_atomic
        tool._record_assistant_turn(thread_id, "The answer", request, None)

        turns = get_thread(thread_id).turns
        assert [(turn.role, turn.content) for turn in turns] == [
            ("user", "Follow-up question"),
            ("assistant", "The answer"),
        ]
        # One outer transaction: the nested blocks of the two add_turn calls join it
        assert commits.count(0) == 1

    def test_busy_store_does_not_fail_the_tool_call(self, tmp_path, monkeypatch, caplog):
        from tools.chat import ChatTool

        monkeypatch.setattr(storage_backend, "_BUSY_TIMEOUT_SECONDS", 0.1)
        store = SQLiteStorage(_store_path(tmp_path))
        monkeypatch.setattr(storage_backend, "_storage_instance", store)
        thread_id = create_thread("chat", {"prompt": "Hello"})
        tool = ChatTool()
        tool._pending_user_turn = ("Follow-up question", [])
        request = SimpleNamespace(absolute_file_paths=[], images=[])

        # Another process holds the write lock past the timeout
        blocker = sqlite3.connect(str(_store_path(tmp_path)), isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")
        try:
            with caplog.at_level(logging.WARNING, logger="tools.chat"):
                tool._record_assistant_turn(thread_id, "The answer", request, None)
        finally:
            blocker.execute("ROLLBACK")
            blocker.close()

        try:
            assert "Failed to store the turns of thread" in caplog.text
            assert get_thread(thread_id).turns == []
        finally:
            store.close()


class TestSizeCap:
    def test_cap_removes_least_recently_used_threads_and_logs(self, tmp_path, caplog):
        store = SQLiteStorage(_store_path(tmp_path), max_bytes=1000)
        try:
            store.setex("thread:old", 60, "x" * 600)
            with caplog.at_level(logging.WARNING, logger="utils.storage_backend"):
                store.setex("thread:new", 60, "y" * 600)

            assert store.get("thread:old") is None
            assert store.get("thread:new") == "y" * 600
            warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
            assert len(warnings) == 1
            assert "size cap" in warnings[0]
            assert "removed the 1 least recently used" in warnings[0]
        finally:
            store.close()

    def test_under_cap_removes_nothing(self, tmp_path, caplog):
        store = SQLiteStorage(_store_path(tmp_path), max_bytes=1000)
        try:
            with caplog.at_level(logging.WARNING, logger="utils.storage_backend"):
                store.setex("thread:a", 60, "x" * 400)
                store.setex("thread:b", 60, "y" * 400)
            assert store.get("thread:a") and store.get("thread:b")
            assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
        finally:
            store.close()

    def test_max_mb_setting(self, monkeypatch):
        monkeypatch.setenv("PAL_THREAD_STORE_MAX_MB", "5")
        assert storage_backend._thread_store_max_bytes() == 5 * 1024 * 1024
        monkeypatch.setenv("PAL_THREAD_STORE_MAX_MB", "nonsense")
        assert storage_backend._thread_store_max_bytes() == 200 * 1024 * 1024


class TestNoSecretsOnDisk:
    def test_secret_keys_are_not_written(self, sqlite_store, tmp_path):
        thread_id = create_thread("chat", {"prompt": "Hello", "api_key": "sk-test-secret-1"})
        assert add_turn(
            thread_id,
            "assistant",
            "Answer",
            model_metadata={
                "usage": {"input_tokens": 3, "output_tokens": 4},
                "headers": {"Authorization": "Bearer secret-2"},
                **CLINK_METADATA,
            },
        )

        path = _store_path(tmp_path)
        on_disk = b"".join(p.read_bytes() for p in path.parent.iterdir() if p.name.startswith(path.name))
        assert b"sk-test-secret-1" not in on_disk
        assert b"secret-2" not in on_disk

        thread = get_thread(thread_id)
        assert thread.initial_context == {"prompt": "Hello"}
        assert thread.turns[0].model_metadata["usage"] == {"input_tokens": 3, "output_tokens": 4}
        assert thread.turns[0].model_metadata["headers"] == {}
        assert thread.turns[0].model_metadata["clink"]["session_id"] == "0199a1b2-codex-session"

    def test_value_without_secrets_is_stored_unchanged(self, sqlite_store):
        value = json.dumps({"prompt": "Hello", "usage": {"total_tokens": 7}})
        sqlite_store.setex("thread:a", 60, value)
        assert sqlite_store.get("thread:a") == value


class TestBackendSelection:
    @pytest.fixture(autouse=True)
    def _no_backend_yet(self, tmp_path, monkeypatch):
        monkeypatch.setattr(storage_backend, "_storage_instance", None)
        monkeypatch.setenv("PAL_THREAD_STORE_PATH", str(_store_path(tmp_path)))

    def test_memory_is_the_default(self, tmp_path, monkeypatch):
        monkeypatch.delenv("PAL_THREAD_STORE", raising=False)

        backend = get_storage_backend()

        assert isinstance(backend, InMemoryStorage)
        assert get_storage_backend() is backend
        assert not _store_path(tmp_path).parent.exists()

    def test_memory_mode_keeps_threads_in_memory(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PAL_THREAD_STORE", "memory")

        thread_id = create_thread("chat", {"prompt": "Hello", "api_key": "kept-in-memory"})
        assert add_turn(thread_id, "user", "Question")
        with thread_transaction():
            assert add_turn(thread_id, "assistant", "Answer")

        assert isinstance(get_storage_backend(), InMemoryStorage)
        thread = get_thread(thread_id)
        assert [turn.content for turn in thread.turns] == ["Question", "Answer"]
        # The memory store does not filter: nothing leaves the process
        assert thread.initial_context["api_key"] == "kept-in-memory"
        assert not _store_path(tmp_path).parent.exists()

    def test_sqlite_setting_selects_sqlite(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PAL_THREAD_STORE", "SQLite")

        backend = get_storage_backend()
        try:
            assert isinstance(backend, SQLiteStorage)
            assert backend.path == _store_path(tmp_path)
        finally:
            backend.close()

    def test_unknown_setting_falls_back_to_memory(self, monkeypatch, caplog):
        monkeypatch.setenv("PAL_THREAD_STORE", "redis")

        with caplog.at_level(logging.WARNING, logger="utils.storage_backend"):
            backend = get_storage_backend()

        assert isinstance(backend, InMemoryStorage)
        assert "Unknown PAL_THREAD_STORE value 'redis'" in caplog.text

    def test_store_that_cannot_open_falls_back_to_memory(self, tmp_path, monkeypatch, caplog):
        blocker = tmp_path / "not-a-folder"
        blocker.write_text("")
        monkeypatch.setenv("PAL_THREAD_STORE", "sqlite")
        monkeypatch.setenv("PAL_THREAD_STORE_PATH", str(blocker / "threads.sqlite3"))

        with caplog.at_level(logging.ERROR, logger="utils.storage_backend"):
            backend = get_storage_backend()

        assert isinstance(backend, InMemoryStorage)
        assert "Cannot open the thread store" in caplog.text


def test_rolled_back_transaction_keeps_no_change(sqlite_store):
    with pytest.raises(RuntimeError):
        with sqlite_store.atomic():
            sqlite_store.setex("thread:a", 60, "{}")
            raise RuntimeError("stop")

    assert sqlite_store.get("thread:a") is None
    assert sqlite_store._depth == 0
