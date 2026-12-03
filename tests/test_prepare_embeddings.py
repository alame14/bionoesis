"""Synthetic fresh-cache preparation; never acquire a real model."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from embedding_helpers import REVISION, snapshot_identity
from embedding_model import REQUIRED_FILES, OPTIONAL_FILES
import prepare_embeddings
from prepare_embeddings import MANIFEST, REPOSITORY, prepare, verify


def install_fake_downloader(monkeypatch, hub):
    def download(model, *, revision, cache_dir, allow_patterns):
        assert revision == REVISION
        assert cache_dir == str(hub)
        assert allow_patterns == [*REQUIRED_FILES, *OPTIONAL_FILES]
        assert "model.safetensors" in allow_patterns
        assert not any("*" in name or name.endswith(".bin") or name.startswith(("onnx/", "openvino/"))
                       for name in allow_patterns)
        return snapshot_identity(hub)["_snapshot"]
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=download))


def test_prepare_and_verify_are_reusable_offline(monkeypatch, tmp_path):
    hub = tmp_path / "fresh-hub"
    install_fake_downloader(monkeypatch, hub)
    manifest = prepare(hub, REVISION)
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    assert verify(hub) == manifest
    assert manifest["sha256"]["model.safetensors"]
    with pytest.raises(ValueError, match="empty"):
        prepare(hub, REVISION)


@pytest.mark.parametrize("revision", ["", "main", "../escape", "a" * 39, "A" * 40])
def test_preparation_requires_immutable_revision(tmp_path, revision):
    with pytest.raises(ValueError, match="immutable"):
        prepare(tmp_path / "fresh-hub", revision)
    assert not (tmp_path / "fresh-hub").exists()


@pytest.mark.parametrize("change", ["weights", "reference", "extra", "manifest", "escape"])
def test_verify_rejects_modified_snapshot(monkeypatch, tmp_path, change):
    hub = tmp_path / "fresh-hub"
    install_fake_downloader(monkeypatch, hub)
    prepare(hub, REVISION)
    snapshot = hub / REPOSITORY / "snapshots" / REVISION
    if change == "weights":
        (snapshot / "model.safetensors").write_bytes(b"changed")
    elif change == "reference":
        (hub / REPOSITORY / "refs/main").write_text("b" * 40)
    elif change == "extra":
        (snapshot / "extra.txt").write_text("unexpected")
    elif change == "manifest":
        manifest = json.loads((hub / MANIFEST).read_text())
        manifest["revision"] = "../escape"
        (hub / MANIFEST).write_text(json.dumps(manifest))
    else:
        (snapshot / "escape").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        verify(hub)


def test_prepare_preserves_nonempty_cache(tmp_path):
    (tmp_path / "personal").write_text("preserve")
    with pytest.raises(ValueError, match="empty"):
        prepare(tmp_path, REVISION)
    assert (tmp_path / "personal").read_text() == "preserve"


@pytest.mark.parametrize("error_type", [OSError, KeyboardInterrupt])
def test_failed_manifest_write_never_publishes_main(monkeypatch, tmp_path, error_type):
    hub = tmp_path / "fresh-hub"
    install_fake_downloader(monkeypatch, hub)

    def fail_dump(value, stream, **kwargs):
        stream.write('{"incomplete":')
        raise error_type("simulated manifest failure")

    monkeypatch.setattr(prepare_embeddings.json, "dump", fail_dump)
    with pytest.raises(error_type):
        prepare(hub, REVISION)
    assert not (hub / REPOSITORY / "refs/main").exists()
    assert (hub / MANIFEST).read_text() == '{"incomplete":'
    assert (hub / REPOSITORY / "snapshots" / REVISION / "model.safetensors").exists()
    with pytest.raises(ValueError, match="empty"):
        prepare(hub, REVISION)


@pytest.mark.parametrize("phase", ["manifest_flush", "verification", "reference_write", "reference_link"])
def test_failure_before_publication_preserves_unpublished_data(monkeypatch, tmp_path, phase):
    hub = tmp_path / "fresh-hub"
    install_fake_downloader(monkeypatch, hub)

    def fail(*args, **kwargs):
        raise OSError("simulated publication failure")

    if phase == "manifest_flush":
        monkeypatch.setattr(prepare_embeddings.os, "fsync", fail)
    elif phase == "verification":
        monkeypatch.setattr(prepare_embeddings, "_verified_manifest", fail)
    elif phase == "reference_link":
        monkeypatch.setattr(prepare_embeddings.os, "link", fail)
    else:
        original_open = Path.open

        def open_file(path, *args, **kwargs):
            if path.name == ".main.pending":
                return fail()
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", open_file)
    with pytest.raises(OSError):
        prepare(hub, REVISION)
    assert not (hub / REPOSITORY / "refs/main").exists()
    assert (hub / MANIFEST).exists()
    with pytest.raises(ValueError, match="empty"):
        prepare(hub, REVISION)


def test_reference_publication_is_atomic_and_never_overwrites(monkeypatch, tmp_path):
    hub = tmp_path / "fresh-hub"
    install_fake_downloader(monkeypatch, hub)
    original_link = prepare_embeddings.os.link
    reference = hub / REPOSITORY / "refs/main"

    def publish(source, destination):
        assert destination == reference
        assert not reference.exists()
        assert Path(source).read_text() == REVISION
        assert prepare_embeddings._verified_manifest(hub)["revision"] == REVISION
        # Simulate another publisher arriving at the commit point.
        reference.write_text("existing-data")
        original_link(source, destination)

    monkeypatch.setattr(prepare_embeddings.os, "link", publish)
    with pytest.raises(FileExistsError):
        prepare(hub, REVISION)
    assert reference.read_text() == "existing-data"
