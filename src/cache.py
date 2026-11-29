"""Versioned, best-effort SQLite storage; no network or model dependencies."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import time

logger = logging.getLogger("bionoesis.cache")
FORMAT_VERSION = 1
APPLICATION_ID = 0x424E4F45
DATABASE_NAME = "cache.sqlite3"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def cache_key(descriptor):
    return hashlib.sha256(canonical(descriptor).encode("utf-8")).hexdigest()


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def default_cache_dir():
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "bionoesis"


@dataclass(frozen=True)
class CacheConfig:
    directory: Path | None = None
    enabled: bool = True
    refresh: bool = False
    ttl_seconds: float = 7 * 86400
    allow_stale: bool = False

    @property
    def path(self):
        return Path(self.directory) if self.directory is not None else default_cache_dir()

    def export(self):
        return {"enabled": self.enabled, "directory": str(self.path.absolute()),
                "refresh": self.refresh, "ttl_seconds": self.ttl_seconds,
                "allow_stale": self.allow_stale, "format_version": FORMAT_VERSION}


@dataclass
class CacheEntry:
    payload: bytes
    created_at: str
    age_seconds: float
    stale: bool


class InvalidCache(ValueError):
    """The selected database is foreign or incompatible."""


class LocalCache:
    """Open lazily; storage failures disable storage, not source acquisition."""

    def __init__(self, config=None, metrics=None):
        self.config = config or CacheConfig()
        self.metrics = metrics
        self.connection = None
        self.failed = False

    def event(self, namespace, key, action, outcome, start, created_at=None, error_type=None):
        event = {"event_id": None, "namespace": namespace, "key": key, "action": action,
                 "outcome": outcome, "duration_seconds": time.perf_counter() - start,
                 "created_at": created_at, "error_type": error_type}
        if self.metrics is not None:
            event["event_id"] = f"c{len(self.metrics.cache_operations) + 1}"
            self.metrics.cache_operations.append(event)
        logger.debug("event=cache_operation namespace=%s action=%s outcome=%s key=%s",
                     namespace, action, outcome, key)

    def failure(self, error):
        self.failed = True
        logger.warning("event=cache_unavailable error_type=%s; continuing without storage", type(error).__name__)
        if self.metrics is not None:
            self.metrics.degrade("cache_unavailable", reason=type(error).__name__)
        self.close()

    def open(self, create=True):
        if self.connection is not None:
            return self.connection
        path = self.config.path
        if ".git" in path.resolve().parts or any(parent.is_symlink() for parent in (path, *path.parents)):
            raise InvalidCache("Unsafe cache directory")
        database = path / DATABASE_NAME
        if database.is_symlink():
            raise InvalidCache("Symbolic cache database refused")
        if not create and not database.exists():
            return None
        if create:
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        new = not database.exists()
        if new:
            descriptor = os.open(database, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
        connection = sqlite3.connect(database, timeout=0.25)
        try:
            application_id = connection.execute("PRAGMA application_id").fetchone()[0]
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if application_id == 0 and version == 0 and not tables and create and new:
                with connection:
                    connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
                    connection.execute(f"PRAGMA user_version={FORMAT_VERSION}")
                    connection.execute("CREATE TABLE entries (namespace TEXT, key TEXT, descriptor TEXT NOT NULL, "
                                       "payload BLOB NOT NULL, digest TEXT NOT NULL, created_at TEXT NOT NULL, "
                                       "PRIMARY KEY(namespace, key))")
            elif application_id != APPLICATION_ID or version != FORMAT_VERSION:
                raise InvalidCache("Foreign or incompatible cache database")
        except BaseException:
            connection.close()
            raise
        self.connection = connection
        return connection

    def get(self, namespace, descriptor, *, expiring=True, ignore_refresh=False):
        start = time.perf_counter()
        key = cache_key(descriptor)
        if not self.config.enabled or (self.config.refresh and not ignore_refresh):
            self.event(namespace, key, "lookup", "bypassed", start)
            return None, "bypassed"
        if self.failed:
            self.event(namespace, key, "lookup", "unavailable", start)
            return None, "unavailable"
        try:
            row = self.open().execute("SELECT descriptor,payload,digest,created_at FROM entries "
                                      "WHERE namespace=? AND key=?", (namespace, key)).fetchone()
            if row is None:
                outcome, entry = "miss", None
            else:
                try:
                    stored_descriptor, payload, digest, created_at = row
                    if stored_descriptor != canonical(descriptor) or hashlib.sha256(payload).hexdigest() != digest:
                        raise ValueError("Invalid cache payload")
                    date = datetime.fromisoformat(created_at)
                    if date.tzinfo is None:
                        raise ValueError("Missing timezone")
                    age = (datetime.now(timezone.utc) - date).total_seconds()
                    if age < 0:
                        raise ValueError("Future cache timestamp")
                    entry = CacheEntry(payload, created_at, age, expiring and age >= self.config.ttl_seconds)
                    outcome = "expired" if entry.stale else "hit"
                except (ValueError, TypeError, OverflowError):
                    outcome, entry = "invalid", None
        except (sqlite3.Error, OSError, InvalidCache) as error:
            self.failure(error)
            self.event(namespace, key, "lookup", "unavailable", start, error_type=type(error).__name__)
            return None, "unavailable"
        self.event(namespace, key, "lookup", outcome, start, entry.created_at if entry else None)
        return entry, outcome

    def put(self, namespace, descriptor, payload, created_at=None):
        if not self.config.enabled or self.failed:
            return
        start = time.perf_counter()
        key, created_at = cache_key(descriptor), created_at or timestamp()
        try:
            with self.open() as connection:
                connection.execute("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?)",
                                   (namespace, key, canonical(descriptor), payload,
                                    hashlib.sha256(payload).hexdigest(), created_at))
        except (sqlite3.Error, OSError, InvalidCache) as error:
            self.failure(error)
            self.event(namespace, key, "write", "error", start, error_type=type(error).__name__)
            return
        self.event(namespace, key, "write", "written", start, created_at)

    def reject_read(self, namespace, descriptor):
        """Correct a storage hit whose decoded content failed caller validation."""
        key = cache_key(descriptor)
        if self.metrics is not None:
            for event in reversed(self.metrics.cache_operations):
                if event["namespace"] == namespace and event["key"] == key and event["action"] == "lookup":
                    event["outcome"] = "invalid"
                    break
        logger.warning("event=cache_entry_invalid namespace=%s key=%s", namespace, key)

    def clear(self):
        """Delete our rows only; never unlink databases, directories, or neighbors."""
        start = time.perf_counter()
        connection = self.open(create=False)
        count = 0
        if connection is not None:
            with connection:
                count = connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
                connection.execute("DELETE FROM entries")
        self.event(None, None, "clear", "cleared", start)
        return count

    def close(self):
        if self.connection is not None:
            try:
                self.connection.close()
            finally:
                self.connection = None
