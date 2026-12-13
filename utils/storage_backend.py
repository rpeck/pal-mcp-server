"""
Storage backends for conversation threads

This module keeps conversation contexts. PAL_THREAD_STORE selects the backend:

- `memory` (default): InMemoryStorage. The threads live in the memory of one PAL process.
- `sqlite`: SQLiteStorage. The threads live in a SQLite file that all PAL processes of the user share,
  so a thread survives a restart and works in another PAL process (issue #56).

Both backends have the same interface: `setex`, `get` and `atomic`.

⚠️  PROCESS-SPECIFIC STORAGE (memory backend): This storage is confined to a single Python process.
    Data stored in one process is NOT accessible from other processes or subprocesses.
    This is why simulator tests that run server.py as separate subprocesses cannot
    share conversation state between tool calls.

Key Features:
- Thread-safe operations using locks
- TTL support with automatic expiration
- Background cleanup thread for memory management
- Singleton pattern for consistent state within a single process
- Drop-in replacement for Redis storage (for single-process scenarios)
"""

import json
import logging
import os
import re
import sqlite3
import stat
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional, Union

from utils.env import get_env

logger = logging.getLogger(__name__)


class InMemoryStorage:
    """Thread-safe in-memory storage for conversation threads"""

    def __init__(self):
        self._store: dict[str, tuple[str, float]] = {}
        # Re-entrant, so that atomic() can hold the lock while get and setex take it again
        self._lock = threading.RLock()
        # Match Redis behavior: cleanup interval based on conversation timeout
        # Run cleanup at 1/10th of timeout interval (e.g., 18 mins for 3 hour timeout)
        timeout_hours = int(get_env("CONVERSATION_TIMEOUT_HOURS", "3") or "3")
        self._cleanup_interval = (timeout_hours * 3600) // 10
        self._cleanup_interval = max(300, self._cleanup_interval)  # Minimum 5 minutes
        self._shutdown = False

        # Start background cleanup thread
        self._cleanup_thread = threading.Thread(target=self._cleanup_worker, daemon=True)
        self._cleanup_thread.start()

        logger.info(
            f"In-memory storage initialized with {timeout_hours}h timeout, cleanup every {self._cleanup_interval//60}m"
        )

    def set_with_ttl(self, key: str, ttl_seconds: int, value: str) -> None:
        """Store value with expiration time"""
        with self._lock:
            expires_at = time.time() + ttl_seconds
            self._store[key] = (value, expires_at)
            logger.debug(f"Stored key {key} with TTL {ttl_seconds}s")

    def get(self, key: str) -> Optional[str]:
        """Retrieve value if not expired"""
        with self._lock:
            if key in self._store:
                value, expires_at = self._store[key]
                if time.time() < expires_at:
                    logger.debug(f"Retrieved key {key}")
                    return value
                else:
                    # Clean up expired entry
                    del self._store[key]
                    logger.debug(f"Key {key} expired and removed")
        return None

    def setex(self, key: str, ttl_seconds: int, value: str) -> None:
        """Redis-compatible setex method"""
        self.set_with_ttl(key, ttl_seconds, value)

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Hold the lock, so that the reads and writes in the block form one step for the threads of this process."""
        with self._lock:
            yield

    def _cleanup_worker(self):
        """Background thread that periodically cleans up expired entries"""
        while not self._shutdown:
            time.sleep(self._cleanup_interval)
            self._cleanup_expired()

    def _cleanup_expired(self):
        """Remove all expired entries"""
        with self._lock:
            current_time = time.time()
            expired_keys = [k for k, (_, exp) in self._store.items() if exp < current_time]
            for key in expired_keys:
                del self._store[key]

            if expired_keys:
                logger.debug(f"Cleaned up {len(expired_keys)} expired conversation threads")

    def shutdown(self):
        """Graceful shutdown of background thread"""
        self._shutdown = True
        if self._cleanup_thread.is_alive():
            self._cleanup_thread.join(timeout=1)


# Settings of the thread store (issue #56)
THREAD_STORE_SETTING = "PAL_THREAD_STORE"
THREAD_STORE_PATH_SETTING = "PAL_THREAD_STORE_PATH"
THREAD_STORE_MAX_MB_SETTING = "PAL_THREAD_STORE_MAX_MB"
DEFAULT_THREAD_STORE_PATH = "~/.pal/threads.sqlite3"
DEFAULT_THREAD_STORE_MAX_MB = 200

# Seconds that a write waits for another PAL process that holds the write lock
_BUSY_TIMEOUT_SECONDS = 30

# Keys that name a secret. SQLiteStorage does not write a value with such a key to disk.
_SECRET_KEY = re.compile(
    r"api[_-]?key|secret|password|passwd|credential|authorization|bearer|private[_-]?key|"
    r"(access|refresh|auth|id|session)[_-]?token",
    re.IGNORECASE,
)


def _drop_secret_keys(data: Any) -> Any:
    """Return a copy of the JSON data without the dict entries whose key names a secret."""
    if isinstance(data, dict):
        return {
            key: _drop_secret_keys(value)
            for key, value in data.items()
            if not (isinstance(key, str) and _SECRET_KEY.search(key))
        }
    if isinstance(data, list):
        return [_drop_secret_keys(item) for item in data]
    return data


def _without_secrets(value: str) -> str:
    """Return the JSON text without the entries whose key names a secret. Return other text unchanged."""
    try:
        data = json.loads(value)
    except ValueError:
        return value
    cleaned = _drop_secret_keys(data)
    if cleaned == data:
        return value
    logger.warning("Thread store: removed an entry with a secret-like key name before writing to disk")
    return json.dumps(cleaned)


def _open_private_file(path: Path) -> None:
    """Make the folder (mode 0700) and the file (mode 0600) of the thread store, before SQLite opens the file."""
    folder = path.parent
    if not folder.exists():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(folder, 0o700)
    elif stat.S_IMODE(folder.stat().st_mode) & 0o077:
        logger.warning(f"Thread store folder {folder} is open to other users. Run: chmod 700 {folder}")
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    # The -wal and -shm files of SQLite get the mode of the database file
    os.chmod(path, 0o600)


class SQLiteStorage:
    """
    Conversation threads in a SQLite file that all PAL processes of the user share (issue #56).

    - The file has mode 0600. A folder that this class makes has mode 0700.
    - WAL mode and `BEGIN IMMEDIATE` transactions let two processes add turns safely.
    - A row expires after its TTL. A write removes the expired rows.
    - When the stored values are larger than the size cap, a write removes the oldest threads and logs a warning.
    - A value is not written with an entry whose key names a secret, for example `api_key`.
    """

    def __init__(self, path: Union[str, Path], max_bytes: int = DEFAULT_THREAD_STORE_MAX_MB * 1024 * 1024):
        self.path = Path(path).expanduser()
        self._max_bytes = max_bytes
        # Re-entrant, so that a transaction can hold the lock while get and setex take it again
        self._lock = threading.RLock()
        self._depth = 0
        _open_private_file(self.path)
        # isolation_level=None: this class starts and ends each transaction itself
        self._conn = sqlite3.connect(
            str(self.path), timeout=_BUSY_TIMEOUT_SECONDS, isolation_level=None, check_same_thread=False
        )
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        with self.atomic():
            # The large value column is last: SQLite then reads size, expires_at and updated_at without the
            # overflow pages of the value, so the size cap does not read the whole file
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS threads ("
                "key TEXT PRIMARY KEY, size INTEGER NOT NULL, expires_at REAL NOT NULL, "
                "updated_at REAL NOT NULL, value TEXT NOT NULL)"
            )
            self._conn.execute("CREATE INDEX IF NOT EXISTS threads_expires_at ON threads (expires_at)")
            self._remove_expired()
        logger.info(f"SQLite thread store opened at {self.path}, size cap {max_bytes // (1024 * 1024)} MB")

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """
        Run the block as one transaction that holds the write lock of the file.

        Another PAL process waits until the block ends. A nested block joins the outer transaction.
        """
        with self._lock:
            outer = self._depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outer:
                    self._conn.execute("ROLLBACK")
                raise
            self._depth -= 1
            if outer:
                try:
                    self._conn.execute("COMMIT")
                except sqlite3.Error:
                    # A failed COMMIT leaves the transaction open: end it, so that the next BEGIN works
                    self._conn.execute("ROLLBACK")
                    raise

    def setex(self, key: str, ttl_seconds: int, value: str) -> None:
        """Store the value for ttl_seconds, then remove the expired rows and apply the size cap."""
        value = _without_secrets(value)
        now = time.time()
        with self.atomic():
            self._conn.execute(
                "INSERT OR REPLACE INTO threads (key, size, expires_at, updated_at, value) VALUES (?, ?, ?, ?, ?)",
                (key, len(value.encode("utf-8")), now + ttl_seconds, now, value),
            )
            self._remove_expired()
            self._apply_size_cap(keep=key)

    def get(self, key: str) -> Optional[str]:
        """Return the value, or None when the key is missing or expired."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM threads WHERE key = ? AND expires_at > ?", (key, time.time())
            ).fetchone()
        return row[0] if row else None

    def _remove_expired(self) -> None:
        removed = self._conn.execute("DELETE FROM threads WHERE expires_at <= ?", (time.time(),)).rowcount
        if removed:
            logger.debug(f"Thread store: removed {removed} expired conversation threads")

    def _apply_size_cap(self, keep: str) -> None:
        """Remove the least recently updated threads until the values fit the size cap. Keep the key `keep`."""
        total = self._conn.execute("SELECT COALESCE(SUM(size), 0) FROM threads").fetchone()[0]
        if total <= self._max_bytes:
            return
        removed = []
        for key, size in self._conn.execute(
            "SELECT key, size FROM threads WHERE key != ? ORDER BY updated_at", (keep,)
        ).fetchall():
            if total <= self._max_bytes:
                break
            removed.append((key,))
            total -= size
        self._conn.executemany("DELETE FROM threads WHERE key = ?", removed)
        logger.warning(
            f"Thread store is over its size cap of {self._max_bytes // (1024 * 1024)} MB "
            f"({THREAD_STORE_MAX_MB_SETTING}): removed the {len(removed)} least recently used conversation threads"
        )

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            self._conn.close()


StorageBackend = Union[InMemoryStorage, SQLiteStorage]

# Global singleton instance
_storage_instance: Optional[StorageBackend] = None
_storage_lock = threading.Lock()


def _thread_store_max_bytes() -> int:
    raw = (get_env(THREAD_STORE_MAX_MB_SETTING) or "").strip()
    if not raw:
        return DEFAULT_THREAD_STORE_MAX_MB * 1024 * 1024
    try:
        megabytes = int(raw)
    except ValueError:
        megabytes = 0
    if megabytes <= 0:
        logger.warning(f"Invalid {THREAD_STORE_MAX_MB_SETTING} value ('{raw}'), using {DEFAULT_THREAD_STORE_MAX_MB} MB")
        megabytes = DEFAULT_THREAD_STORE_MAX_MB
    return megabytes * 1024 * 1024


def _create_storage_backend() -> StorageBackend:
    """Make the backend that PAL_THREAD_STORE selects. When the SQLite file cannot open, keep threads in memory."""
    kind = (get_env(THREAD_STORE_SETTING, "memory") or "memory").strip().lower()
    if kind == "sqlite":
        path = Path(get_env(THREAD_STORE_PATH_SETTING) or DEFAULT_THREAD_STORE_PATH).expanduser()
        try:
            return SQLiteStorage(path, _thread_store_max_bytes())
        except (OSError, sqlite3.Error) as exc:
            logger.error(f"Cannot open the thread store {path} ({exc}). PAL keeps conversation threads in memory.")
    elif kind != "memory":
        logger.warning(f"Unknown {THREAD_STORE_SETTING} value '{kind}'. PAL keeps conversation threads in memory.")
    storage = InMemoryStorage()
    logger.info("Initialized in-memory conversation storage")
    return storage


def get_storage_backend() -> StorageBackend:
    """Get the global storage instance (singleton pattern)"""
    global _storage_instance
    if _storage_instance is None:
        with _storage_lock:
            if _storage_instance is None:
                _storage_instance = _create_storage_backend()
    return _storage_instance
