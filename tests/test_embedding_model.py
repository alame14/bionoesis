"""Static identity and controlled local-load proofs using synthetic snapshots."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import embedding_model
from embedding_model import cache_identity, inspect_snapshot, verify_loaded_encoder
from embedding_helpers import configure_encoder, snapshot_identity
from instrumentation import RunMetrics
import retrieval
import numpy as np
from cache import CacheConfig, LocalCache
from europe_pmc import Document


def change_json(identity, relative, update):
    path = Path(identity["_snapshot"]) / relative
    data = json.loads(path.read_text())
    update(data)
    path.write_text(json.dumps(data))


def test_resolution_is_offline_lightweight_and_respects_cache_override(tmp_path, monkeypatch):
    installed = snapshot_identity(tmp_path / "hub")
    lookup = Mock(return_value=installed["_snapshot"] + "/config.json")
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(try_to_load_from_cache=lookup))
    monkeypatch.setenv("SENTENCE_TRANSFORMERS_HOME", str(tmp_path / "hub"))
    for module in ("torch", "sentence_transformers", "transformers"):
        monkeypatch.setitem(sys.modules, module, None)
    identity = embedding_model.embedding_identity()
    assert identity["revision"] == installed["revision"]
    assert identity["encoding"]["version"] == 3
    assert identity["encoding"]["backend"] == "torch"
    lookup.assert_called_once_with(embedding_model.EMBEDDING_MODEL, "config.json", revision="main",
                                   cache_dir=str(tmp_path / "hub"))


@pytest.mark.parametrize("cached", [None, object()])
def test_missing_identity_never_loads_or_claims_a_revision(monkeypatch, cached):
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(try_to_load_from_cache=lambda *a, **k: cached))
    identity = embedding_model.embedding_identity()
    assert identity["revision"] is None
    factory = Mock(side_effect=AssertionError("encoder forbidden"))
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))
    with pytest.raises(ValueError, match="identifiable local"):
        retrieval.load_encoder(identity, RunMetrics())
    factory.assert_not_called()


@pytest.mark.parametrize("relative", embedding_model.REQUIRED_FILES)
def test_incomplete_snapshot_rejected_before_encoder_import(tmp_path, relative):
    identity = snapshot_identity(tmp_path)
    (Path(identity["_snapshot"]) / relative).unlink()
    with pytest.raises((OSError, ValueError)):
        inspect_snapshot(identity["_snapshot"])


@pytest.mark.parametrize("mutation", ["modules", "escape", "tokenizer", "redirect", "pooling", "sentence", "adapter", "defaults", "normalize"])
def test_unsupported_snapshot_cannot_establish_identity(tmp_path, mutation):
    identity = snapshot_identity(tmp_path)
    root = Path(identity["_snapshot"])
    if mutation == "modules":
        change_json(identity, "modules.json", lambda value: value.pop())
    elif mutation == "escape":
        change_json(identity, "modules.json", lambda value: value[1].update(path="../other"))
    elif mutation == "tokenizer":
        change_json(identity, "tokenizer_config.json", lambda value: value.update(tokenizer_class="Other"))
    elif mutation == "redirect":
        change_json(identity, "config.json", lambda value: value.update(auto_map={}))
    elif mutation == "pooling":
        change_json(identity, "1_Pooling/config.json", lambda value: value.update(pooling_mode_cls_token=True))
    elif mutation == "sentence":
        change_json(identity, "sentence_bert_config.json", lambda value: value.update(tokenizer_name_or_path="other"))
    elif mutation == "adapter":
        (root / "adapter_config.json").write_text("{}")
    elif mutation == "defaults":
        (root / "config_sentence_transformers.json").write_text('{"default_prompt_name":"query"}')
    else:
        (root / "2_Normalize").mkdir()
        (root / "2_Normalize/config.json").write_text('{"module_output_name":"other"}')
    with pytest.raises(ValueError):
        inspect_snapshot(root)


def test_normalize_without_directory_and_shared_blob_chain_are_supported(tmp_path):
    identity = snapshot_identity(tmp_path / "hub")
    root = Path(identity["_snapshot"])
    assert not (root / "2_Normalize").exists()
    weights = root / "model.safetensors"
    shared = tmp_path / "hub/blobs/ab/shared"
    shared.parent.mkdir(parents=True)
    weights.rename(shared)
    repository_blob = root.parent.parent / "blobs/repository-id"
    repository_blob.parent.mkdir()
    repository_blob.symlink_to(shared)
    weights.symlink_to(repository_blob)
    actual = inspect_snapshot(root)
    assert actual["_signature"][3][1] == str(shared)


@pytest.mark.parametrize("broken", [False, True])
def test_external_or_broken_blob_is_rejected(tmp_path, broken):
    identity = snapshot_identity(tmp_path / "hub")
    path = Path(identity["_snapshot"]) / "model.safetensors"
    path.unlink()
    external = tmp_path / "outside"
    if not broken:
        external.write_bytes(b"not trusted")
    path.symlink_to(external)
    with pytest.raises((ValueError, OSError)):
        inspect_snapshot(identity["_snapshot"])


def test_invalid_repository_and_revision_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="location"):
        inspect_snapshot(tmp_path / "snapshots/not-a-commit")


def test_machine_paths_and_file_timestamps_are_not_cache_identity(tmp_path):
    left = snapshot_identity(tmp_path / "left")
    right = snapshot_identity(tmp_path / "right")
    assert left != right
    assert cache_identity(left) == cache_identity(right)


def test_exact_snapshot_is_loaded_even_if_main_moves(tmp_path, monkeypatch):
    identity = snapshot_identity(tmp_path)
    fake = configure_encoder(Mock(), identity)
    factory = Mock(return_value=fake)
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))
    refs = Path(identity["_snapshot"]).parent.parent / "refs"
    refs.mkdir()
    (refs / "main").write_text("b" * 40)
    retrieval.load_encoder(identity, RunMetrics())
    factory.assert_called_once_with(identity["_snapshot"], local_files_only=True, trust_remote_code=False,
                                    backend="torch", model_kwargs={"use_safetensors": True})
    assert verify_loaded_encoder(fake, identity) is True


@pytest.mark.parametrize("mutation", ["config_path", "tokenizer_path", "tokenizer_class", "model_class", "module", "dimension", "pooling", "normalize", "prompt", "length", "file"])
def test_loaded_contradiction_is_an_explicit_failure(tmp_path, mutation):
    identity = snapshot_identity(tmp_path)
    fake = configure_encoder(Mock(), identity)
    first = fake._modules["0"]
    if mutation == "config_path":
        first.auto_model.config._name_or_path = "/another/snapshot"
    elif mutation == "tokenizer_path":
        first.tokenizer.name_or_path = "/another/snapshot"
    elif mutation == "tokenizer_class":
        first.tokenizer = SimpleNamespace(name_or_path=identity["_snapshot"])
    elif mutation == "model_class":
        first.auto_model = SimpleNamespace(config=first.auto_model.config)
    elif mutation == "module":
        fake._modules.pop("2")
    elif mutation == "dimension":
        first.auto_model.config.hidden_size = 3
    elif mutation == "pooling":
        fake._modules["1"].pooling_mode = ("mean", "max")
    elif mutation == "normalize":
        fake._modules["2"].module_output_name = "other"
    elif mutation == "prompt":
        fake.default_prompt_name = "query"
    elif mutation == "length":
        fake.max_seq_length = 128
    else:
        (Path(identity["_snapshot"]) / "model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="contradict|changed"):
        verify_loaded_encoder(fake, identity)


def test_missing_commit_is_supported_but_missing_path_proof_is_not(tmp_path):
    identity = snapshot_identity(tmp_path)
    fake = configure_encoder(Mock(), identity)
    del fake._modules["0"].auto_model.config._commit_hash
    assert verify_loaded_encoder(fake, identity)
    fake._modules["0"].tokenizer.name_or_path = None
    assert verify_loaded_encoder(fake, identity) is False


def test_legacy_loaded_pooling_has_the_same_proof_requirements(tmp_path):
    identity = snapshot_identity(tmp_path)
    fake = configure_encoder(Mock(), identity)
    pooling = fake._modules["1"]
    del pooling.pooling_mode
    del pooling.embedding_dimension
    for key, value in identity["_pooling"].items():
        setattr(pooling, key, value)
    assert verify_loaded_encoder(fake, identity)
    pooling.pooling_mode_cls_token = True
    with pytest.raises(ValueError, match="pooling"):
        verify_loaded_encoder(fake, identity)


def test_real_local_resolution_cold_warm_never_reads_weight_or_tokenizer_payloads(tmp_path, monkeypatch):
    installed = snapshot_identity(tmp_path / "hub")
    lookup = Mock(return_value=installed["_snapshot"] + "/config.json")
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(try_to_load_from_cache=lookup))
    monkeypatch.setattr(retrieval, "embedding_identity", embedding_model.embedding_identity)
    fake = configure_encoder(Mock(), installed)
    fake.encode.side_effect = lambda value, **kw: np.array([[1., 0.]], dtype=np.float32) if isinstance(value, list) else np.array([1., 0.], dtype=np.float32)
    factory = Mock(return_value=fake)
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))
    open_file = Path.open

    def guarded_open(path, *args, **kwargs):
        assert path.name not in ("model.safetensors", "tokenizer.json", "sentencepiece.bpe.model")
        return open_file(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    cache = LocalCache(CacheConfig(tmp_path / "cache"))
    passages = [retrieval.Passage("Evidence", Document("MED:1", "Title", "A", "2026", "url", "Evidence", "abstract"))]
    cold = RunMetrics()
    retrieval.semantic_search("q", passages, None, cache=cache, metrics=cold)
    assert cold.embedding_provenance["loaded_verification"] == "passed"
    assert cache.connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 2
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    monkeypatch.setitem(sys.modules, "torch", None)
    warm = RunMetrics()
    retrieval.semantic_search("q", passages, None, cache=cache, metrics=warm)
    factory.assert_called_once()
    assert fake.encode.call_count == 2
    assert lookup.call_count == 2
    assert warm.embedding_identity == cold.embedding_identity
    assert warm.embedding_provenance["vectors_reused_without_loading"]
    assert warm.embedding_provenance["loaded_verification"] == "not_performed"
    assert warm.stage_durations["embedding_identity_resolution"] is not None
    assert warm.stage_durations["embedding_loaded_verification"] is None
    assert warm.avoided["query_encodings"] == 1
    cache.close()


def test_wrong_encoded_dimension_cannot_be_persisted(tmp_path, monkeypatch):
    identity = snapshot_identity(tmp_path / "hub")
    monkeypatch.setattr(retrieval, "embedding_identity", lambda: identity)
    fake = configure_encoder(Mock(), identity)
    fake.encode.side_effect = [np.array([[1., 0., 0.]], dtype=np.float32), np.array([1., 0., 0.], dtype=np.float32)]
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=Mock(return_value=fake)))
    cache = LocalCache(CacheConfig(tmp_path / "cache"))
    passage = retrieval.Passage("Evidence", Document("MED:1", "T", "A", "2026", "url", "Evidence", "abstract"))
    with pytest.raises(ValueError, match="dimension contradicts"):
        retrieval.semantic_search("q", [passage], None, cache=cache)
    assert cache.connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    cache.close()
