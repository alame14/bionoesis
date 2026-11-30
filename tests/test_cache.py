"""Isolated SQLite, lifecycle, CLI maintenance and embedding compatibility tests."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from cache import CacheConfig, LocalCache, InvalidCache, cache_key, DATABASE_NAME
from europe_pmc import Document
from instrumentation import RunMetrics
import main
import retrieval
from retrieval import Passage, semantic_search, vector_payload
from retrieval import embedding_identity as resolve_local_embedding_identity


def test_keys_are_stable_and_sensitive():
    assert cache_key({"b": 1, "a": 2}) == cache_key({"a": 2, "b": 1})
    assert cache_key({"a": " x"}) != cache_key({"a": "x"})
    assert cache_key({"a": 1}) != cache_key({"a": 2})


def test_persistence_expiry_refresh_and_original_date(tmp_path):
    created = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    cache = LocalCache(CacheConfig(tmp_path))
    cache.put("api", {"q": 1}, b"data", created)
    cache.close()
    cache = LocalCache(CacheConfig(tmp_path))
    entry, outcome = cache.get("api", {"q": 1})
    assert outcome == "hit" and entry.payload == b"data" and entry.created_at == created
    cache.config = replace(cache.config, ttl_seconds=1)
    entry, outcome = cache.get("api", {"q": 1})
    assert outcome == "expired" and entry.stale
    assert cache.connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 1
    assert cache.get("api", {"q": 1}, expiring=False)[1] == "hit"
    cache.config = replace(cache.config, refresh=True)
    assert cache.get("api", {"q": 1}) == (None, "bypassed")
    cache.close()


@pytest.mark.parametrize("timestamp", ["bad", "2020-01-01", "2999-01-01T00:00:00+00:00"])
def test_invalid_timestamps_are_not_fresh(tmp_path, timestamp):
    cache = LocalCache(CacheConfig(tmp_path))
    cache.put("api", {}, b"data", timestamp)
    assert cache.get("api", {}) == (None, "invalid")
    cache.close()


def test_integrity_and_unrelated_file_preserved_by_clear(tmp_path):
    neighbor = tmp_path / "important.txt"
    neighbor.write_text("keep")
    cache = LocalCache(CacheConfig(tmp_path))
    cache.put("api", {}, b"original")
    cache.connection.execute("UPDATE entries SET payload=?", (b"corrupt",))
    assert cache.get("api", {}) == (None, "invalid")
    cache.connection.commit()
    assert cache.clear() == 1
    assert neighbor.read_text() == "keep"
    assert (tmp_path / DATABASE_NAME).exists()
    cache.close()


def test_no_cache_and_absent_clear_do_not_create_storage(tmp_path):
    directory = tmp_path / "absent"
    cache = LocalCache(CacheConfig(directory, enabled=False))
    cache.get("api", {})
    cache.put("api", {}, b"x")
    assert not directory.exists()
    assert LocalCache(CacheConfig(directory)).clear() == 0
    assert not directory.exists()


def test_foreign_database_is_preserved(tmp_path):
    path = tmp_path / DATABASE_NAME
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE important (value TEXT)")
    before = path.read_bytes()
    cache = LocalCache(CacheConfig(tmp_path))
    with pytest.raises(InvalidCache):
        cache.clear()
    assert path.read_bytes() == before


def test_symbolic_database_is_refused(tmp_path):
    target = tmp_path / "target"
    target.write_text("keep")
    (tmp_path / DATABASE_NAME).symlink_to(target)
    with pytest.raises(InvalidCache):
        LocalCache(CacheConfig(tmp_path)).clear()
    assert target.read_text() == "keep"


@pytest.mark.parametrize("error", [sqlite3.OperationalError("locked"), OSError("disk full"), InvalidCache("version")])
def test_storage_failure_disables_cache_and_is_traced(tmp_path, monkeypatch, error):
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    monkeypatch.setattr(cache, "open", Mock(side_effect=error))
    assert cache.get("api", {}) == (None, "unavailable")
    cache.put("api", {}, b"x")
    assert cache.failed and metrics.degradations[0]["kind"] == "cache_unavailable"
    assert metrics.cache_operations[0]["error_type"] == type(error).__name__


def test_write_failure_preserves_old_transaction(tmp_path, monkeypatch):
    cache = LocalCache(CacheConfig(tmp_path))
    cache.put("api", {}, b"old")
    with pytest.raises(KeyboardInterrupt):
        with cache.connection:
            cache.connection.execute("UPDATE entries SET payload=?", (b"new",))
            raise KeyboardInterrupt
    assert cache.get("api", {})[0].payload == b"old"
    cache.close()


@pytest.mark.parametrize("options", [
    ["--no-cache", "--refresh-cache"], ["--clear-cache", "--question", "q"],
    ["--cache-ttl-days", "nan"], ["--cache-ttl-days", "0"], ["--cache-ttl-days", "inf"],
    ["--no-cache", "--allow-stale-cache"], ["--refresh-cache", "--allow-stale-cache"],
    ["--clear-cache", "--allow-stale-cache"],
])
def test_invalid_cache_options_do_not_network(monkeypatch, options):
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    monkeypatch.setattr(sys, "argv", ["main.py", *options])
    with pytest.raises(SystemExit, match="2"):
        main.main()
    get.assert_not_called()


def test_clear_cli_needs_no_protein_or_ollama(tmp_path, monkeypatch, capsys):
    get = Mock()
    monkeypatch.setattr(main.requests, "get", get)
    monkeypatch.setattr(sys, "argv", ["main.py", "--clear-cache", "--cache-dir", str(tmp_path / "absent")])
    main.main()
    get.assert_not_called()
    assert "Cache entries cleared: 0" in capsys.readouterr().out


def passage(text="one"):
    return Passage(text, Document("MED:1", "Title", "Authors", "2026", "url", text, "abstract"))


def encoder(monkeypatch, dimension=2):
    fake = Mock()
    fake._first_module.return_value.auto_model.config._commit_hash = "offline-test-revision"
    def encode(text, **kwargs):
        row = np.zeros(dimension, dtype=np.float32)
        row[0] = 1
        return np.stack([row for _ in text]) if isinstance(text, list) else row
    fake.encode.side_effect = encode
    factory = Mock(return_value=fake)
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))
    return fake, factory


def test_complete_cache_avoids_encoder_and_preserves_provenance(tmp_path, monkeypatch):
    fake, factory = encoder(monkeypatch)
    cache = LocalCache(CacheConfig(tmp_path))
    doc_passage = passage()
    first = semantic_search("q", [doc_passage], None, cache=cache)
    assert factory.call_count == 1
    fake.encode.reset_mock()
    factory.reset_mock()
    # Any accidental attempt to import an encoder is now fatal.
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    metrics = RunMetrics()
    second = semantic_search("q", [doc_passage], None, cache=cache, metrics=metrics)
    assert first[0].score == second[0].score
    assert second[0].document is doc_passage.document
    factory.assert_not_called()
    fake.encode.assert_not_called()
    assert metrics.stage_durations["passage_embeddings"] is None
    assert metrics.avoided == {"http_requests": 0, "passage_encodings": 1,
                               "query_encodings": 1, "embedding_model_loads": 1}
    cache.close()


def test_partial_cache_only_calculates_missing_vectors(tmp_path, monkeypatch):
    fake, factory = encoder(monkeypatch)
    cache = LocalCache(CacheConfig(tmp_path))
    semantic_search("q", [passage()], None, cache=cache)
    fake.encode.reset_mock()
    metrics = RunMetrics()
    metrics.statistics["documentary"] = {}
    semantic_search("new question", [passage(), passage("new passage")], None, cache=cache, metrics=metrics)
    assert fake.encode.call_args_list[0].args[0] == ["passage: new passage"]
    assert fake.encode.call_args_list[1].args[0] == "query: new question"
    assert metrics.statistics["documentary"]["passages_vectorized"] == 1
    assert metrics.statistics["documentary"]["passage_embeddings_reused"] == 1
    assert metrics.statistics["documentary"]["query_embeddings_calculated"] == 1
    cache.close()


def test_revision_change_never_mixes_vectors(tmp_path, monkeypatch):
    fake, factory = encoder(monkeypatch)
    cache = LocalCache(CacheConfig(tmp_path))
    semantic_search("q", [passage()], None, cache=cache)
    monkeypatch.setattr(retrieval, "embedding_identity", lambda: {"name": "model", "revision": "other", "encoding": {}})
    fake._first_module.return_value.auto_model.config._commit_hash = "other"
    fake.encode.reset_mock()
    semantic_search("q", [passage()], None, cache=cache)
    assert fake.encode.call_count == 2
    assert factory.call_args.kwargs["revision"] == "other"
    cache.close()


def test_partial_cache_dimension_mismatch_recomputes_all(tmp_path, monkeypatch):
    encoder(monkeypatch, 2)
    cache = LocalCache(CacheConfig(tmp_path))
    semantic_search("q", [passage()], None, cache=cache)
    fake, _ = encoder(monkeypatch, 3)
    metrics = RunMetrics()
    result = semantic_search("new", [passage()], None, cache=cache, metrics=metrics)
    assert result[0].score == 1
    assert metrics.avoided["passage_encodings"] == 0
    assert fake.encode.call_count == 3
    cache.close()


@pytest.mark.parametrize("vector", [np.array([float("nan")], dtype=np.float32),
                                     np.array([[1]], dtype=np.float32), np.array([1], dtype=np.int32)])
def test_invalid_vectors_refused(vector):
    with pytest.raises(ValueError):
        retrieval.decode_vector(vector_payload(vector))


def test_loaded_revision_mismatch_stops_before_mixing_or_writing(tmp_path, monkeypatch):
    fake, _ = encoder(monkeypatch)
    fake._first_module.return_value.auto_model.config._commit_hash = "unexpected-revision"
    cache = LocalCache(CacheConfig(tmp_path))
    with pytest.raises(ValueError, match="immutable revision"):
        semantic_search("q", [passage()], None, cache=cache)
    fake.encode.assert_not_called()
    assert cache.connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    cache.close()


def test_unknown_revision_is_identified_from_loaded_model_not_mutable_alias(tmp_path, monkeypatch):
    fake, _ = encoder(monkeypatch)
    fake._first_module.return_value.auto_model.config._commit_hash = "loaded-commit"
    resolver = Mock(return_value={"name": "model", "revision": None, "encoding": {}})
    monkeypatch.setattr(retrieval, "embedding_identity", resolver)
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    semantic_search("q", [passage()], None, cache=cache, metrics=metrics)
    resolver.assert_called_once()
    assert metrics.embedding_identity["revision"] == "loaded-commit"
    descriptors = [json.loads(row[0]) for row in cache.connection.execute("SELECT descriptor FROM entries")]
    assert len(descriptors) == 2
    assert all(item["identity"]["revision"] == "loaded-commit" for item in descriptors)
    cache.close()


def test_unknown_unidentifiable_revision_does_not_persist_vectors(tmp_path, monkeypatch):
    fake, _ = encoder(monkeypatch)
    fake._first_module.return_value.auto_model.config._commit_hash = None
    monkeypatch.setattr(retrieval, "embedding_identity", lambda: {"name": "model", "revision": None, "encoding": {}})
    cache = LocalCache(CacheConfig(tmp_path))
    result = semantic_search("q", [passage()], None, cache=cache)
    assert result[0].score == 1 and cache.connection is None
    assert not (tmp_path / DATABASE_NAME).exists()


def test_caller_supplied_encoder_never_uses_shared_model_identity(tmp_path, monkeypatch):
    fake, _ = encoder(monkeypatch)
    cache = LocalCache(CacheConfig(tmp_path))
    semantic_search("q", [passage()], fake, cache=cache)
    assert cache.connection is None


def test_semantically_invalid_vector_is_reported_as_invalid_not_hit(tmp_path, monkeypatch):
    encoder(monkeypatch)
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    identity = retrieval.embedding_identity()
    descriptor = {"identity": identity, "text": "passage: one"}
    cache.put("passage_embedding", descriptor, vector_payload(np.zeros(2, dtype=np.float32)))
    metrics.cache_operations.clear()
    semantic_search("q", [passage()], None, cache=cache)
    assert metrics.cache_summary()["counters"]["passage_embedding"]["lookup_invalid"] == 1
    cache.close()


def test_local_identity_resolution_is_lightweight_and_offline(monkeypatch):
    lookup = Mock(return_value="/synthetic/snapshots/immutable-commit/config.json")
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(try_to_load_from_cache=lookup))
    monkeypatch.setattr(retrieval, "version", lambda package: "test-version")
    identity = resolve_local_embedding_identity()
    assert identity["revision"] == "immutable-commit"
    assert identity["encoding"]["max_seq_length"] == 512
    assert identity["encoding"]["version"] == 2
    assert identity["encoding"]["torch"] == "test-version"
    lookup.assert_called_once_with(retrieval.EMBEDDING_MODEL, "config.json", revision="main")


def test_all_cached_dimensions_must_be_compatible(tmp_path, monkeypatch):
    fake, factory = encoder(monkeypatch)
    cache = LocalCache(CacheConfig(tmp_path))
    semantic_search("q", [passage()], None, cache=cache)
    identity = retrieval.embedding_identity()
    cache.put("query_embedding", {"identity": identity, "text": "query: q"},
              vector_payload(np.array([1, 0, 0], dtype=np.float32)))
    fake.encode.reset_mock()
    semantic_search("q", [passage()], None, cache=cache)
    assert fake.encode.call_count == 2
    cache.close()


def test_known_local_but_unknown_loaded_revision_discards_partial_cache(tmp_path, monkeypatch):
    fake, _ = encoder(monkeypatch)
    fake._first_module.return_value.auto_model.config._commit_hash = "offline-test-revision"
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    semantic_search("q", [passage()], None, cache=cache, metrics=metrics)
    before = cache.connection.execute("SELECT key,payload FROM entries ORDER BY key").fetchall()
    fake._first_module.return_value.auto_model.config._commit_hash = None
    fake.encode.reset_mock()
    metrics.cache_operations.clear()
    metrics.avoided = dict.fromkeys(metrics.avoided, 0)
    metrics.statistics["documentary"] = {}
    semantic_search("new", [passage()], None, cache=cache, metrics=metrics)
    assert metrics.embedding_identity["revision"] is None
    assert fake.encode.call_args_list[0].args[0] == ["passage: one"]
    assert metrics.avoided["passage_encodings"] == 0
    assert metrics.cache_summary()["counters"]["passage_embedding"]["lookup_invalid"] == 1
    assert before == cache.connection.execute("SELECT key,payload FROM entries ORDER BY key").fetchall()
    assert not any(event["action"] == "write" for event in metrics.cache_operations)
    cache.close()


def test_known_local_unknown_loaded_revision_never_persists_cold(tmp_path, monkeypatch):
    fake, _ = encoder(monkeypatch)
    fake._first_module.return_value.auto_model.config._commit_hash = None
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    semantic_search("q", [passage()], None, cache=cache, metrics=metrics)
    assert metrics.embedding_identity["revision"] is None
    assert not any(event["action"] == "write" for event in metrics.cache_operations)
    cache.close()


@pytest.mark.parametrize("partial", [False, True])
def test_dimension_rejection_corrects_all_cache_hits(tmp_path, monkeypatch, partial):
    fake, _ = encoder(monkeypatch)
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    semantic_search("q", [passage()], None, cache=cache, metrics=metrics)
    if partial:
        encoder(monkeypatch, 3)
    else:
        identity = retrieval.embedding_identity()
        cache.put("query_embedding", {"identity": identity, "text": "query: q"},
                  vector_payload(np.array([1, 0, 0], dtype=np.float32)))
    metrics.cache_operations.clear()
    semantic_search("new" if partial else "q", [passage()], None, cache=cache, metrics=metrics)
    assert not any(event["outcome"] == "hit" for event in metrics.cache_operations)
    assert sum(event["outcome"] == "invalid" for event in metrics.cache_operations) == (1 if partial else 2)
    cache.close()


def test_provenance_without_cache_is_observed_from_loaded_encoder(monkeypatch, tmp_path):
    fake, _ = encoder(monkeypatch)
    fake._first_module.return_value.auto_model.config._commit_hash = "offline-test-revision"
    metrics = RunMetrics()
    cache = LocalCache(CacheConfig(tmp_path / "absent", enabled=False), metrics)
    monkeypatch.setattr(cache, "open", Mock(side_effect=AssertionError("storage forbidden")))
    semantic_search("q", [passage()], None, cache=cache, metrics=metrics)
    assert metrics.embedding_identity["revision"] == "offline-test-revision"
    assert not (tmp_path / "absent").exists()


def test_legacy_encoding_contract_is_not_reused(tmp_path, monkeypatch):
    fake, _ = encoder(monkeypatch)
    identity = {"name": retrieval.EMBEDDING_MODEL, "revision": "offline-test-revision", "encoding": {"version": 2}}
    monkeypatch.setattr(retrieval, "embedding_identity", lambda: identity)
    cache = LocalCache(CacheConfig(tmp_path))
    legacy = {**identity, "encoding": {"version": 1}}
    for text, namespace in [("passage: one", "passage_embedding"), ("query: q", "query_embedding")]:
        cache.put(namespace, {"identity": legacy, "text": text}, vector_payload(np.array([1, 0], dtype=np.float32)))
    semantic_search("q", [passage()], None, cache=cache)
    assert fake.encode.call_count == 2
    cache.close()


def test_partial_revision_mismatch_preserves_existing_cache(tmp_path, monkeypatch):
    fake, _ = encoder(monkeypatch)
    cache = LocalCache(CacheConfig(tmp_path))
    semantic_search("q", [passage()], None, cache=cache)
    before = cache.connection.execute("SELECT key,payload FROM entries ORDER BY key").fetchall()
    fake.encode.reset_mock()
    fake._first_module.return_value.auto_model.config._commit_hash = "other"
    with pytest.raises(ValueError, match="immutable revision"):
        semantic_search("new", [passage()], None, cache=cache)
    fake.encode.assert_not_called()
    assert before == cache.connection.execute("SELECT key,payload FROM entries ORDER BY key").fetchall()
    cache.close()


def test_no_cache_unknown_local_identity_uses_only_loaded_revision(monkeypatch):
    encoder(monkeypatch)
    monkeypatch.setattr(retrieval, "embedding_identity", lambda: {
        "name": retrieval.EMBEDDING_MODEL, "revision": None, "encoding": {"version": 2}})
    metrics = RunMetrics()
    semantic_search("q", [passage()], None, metrics=metrics)
    assert metrics.embedding_identity["revision"] == "offline-test-revision"


def test_duplicate_passages_keep_actual_unique_compute_counts(tmp_path, monkeypatch):
    encoder(monkeypatch)
    metrics = RunMetrics()
    metrics.statistics["documentary"] = {}
    cache = LocalCache(CacheConfig(tmp_path), metrics)
    semantic_search("q", [passage(), passage()], None, metrics=metrics, cache=cache)
    assert metrics.statistics["documentary"]["passages_vectorized"] == 1
    semantic_search("q", [passage(), passage()], None, metrics=metrics, cache=cache)
    assert metrics.statistics["documentary"]["passages_vectorized"] == 0
    assert metrics.statistics["documentary"]["passage_embeddings_reused"] == 2
    cache.close()
