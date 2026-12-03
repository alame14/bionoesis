"""Synthetic fresh-cache preparation; never acquire a real model."""

import json
import sys
from types import SimpleNamespace

import pytest

from embedding_helpers import REVISION, snapshot_identity
from prepare_embeddings import MANIFEST, REPOSITORY, prepare, verify


def install_fake_downloader(monkeypatch, hub):
    def download(model, *, revision, cache_dir):
        assert revision == REVISION
        assert cache_dir == str(hub)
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
