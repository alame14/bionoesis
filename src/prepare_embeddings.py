"""Explicit fresh-volume E5 acquisition and offline SHA-256 verification.

This utility is never called by API startup. The manifest detects later changes,
not an untrusted upstream or coordinated modification of model and manifest.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re

from embedding_model import EMBEDDING_MODEL, REQUIRED_FILES, OPTIONAL_FILES, inspect_snapshot

REPOSITORY = "models--intfloat--multilingual-e5-small"
MANIFEST = "bionoesis-e5-manifest.json"


def snapshot_hashes(snapshot, hub):
    """Hash the actual files, retaining Hub blob symlinks within the volume."""
    hashes = {}
    for path in sorted(snapshot.rglob("*")):
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(hub.resolve()):
            raise ValueError("Snapshot file escapes the selected Hub cache")
        if resolved.is_file():
            with path.open("rb") as stream:
                hashes[path.relative_to(snapshot).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def _verified_manifest(cache_dir):
    """Check the complete manifest before publishing a resolver-visible reference."""
    hub = Path(cache_dir)
    manifest = json.loads((hub / MANIFEST).read_text(encoding="utf-8"))
    revision = manifest.get("revision", "")
    if (manifest.get("schema_version") != 1 or manifest.get("model") != EMBEDDING_MODEL
            or not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision)):
        raise ValueError("Invalid E5 manifest identity")
    snapshot = hub / REPOSITORY / "snapshots" / revision
    inspect_snapshot(snapshot)
    if snapshot_hashes(snapshot, hub) != manifest.get("sha256"):
        raise ValueError("E5 snapshot integrity mismatch")
    return manifest


def verify(cache_dir):
    """Verify local recipe and all recorded bytes without network or model loads."""
    manifest = _verified_manifest(cache_dir)
    reference = Path(cache_dir) / REPOSITORY / "refs/main"
    if reference.read_text(encoding="utf-8").strip() != manifest["revision"]:
        raise ValueError("E5 main reference does not match the prepared revision")
    return manifest


def _publish_reference(reference, revision):
    """Publish a complete main ref atomically without replacing existing data."""
    reference.parent.mkdir(parents=True, exist_ok=True)
    pending = reference.with_name(".main.pending")
    with pending.open("x", encoding="utf-8") as stream:
        stream.write(revision)
        stream.flush()
        os.fsync(stream.fileno())
    # Same-filesystem hard linking is atomic and refuses an existing destination.
    os.link(pending, reference)
    pending.unlink()


def prepare(cache_dir, revision):
    """Download only into an empty, explicitly selected cache; never clear data."""
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Select an immutable 40-character lowercase E5 commit SHA")
    hub = Path(cache_dir)
    if any(path.is_symlink() for path in (hub, *hub.parents)):
        raise ValueError("Symbolic cache directory refused")
    hub.mkdir(parents=True, exist_ok=True)
    if any(hub.iterdir()):
        raise ValueError("Preparation requires an empty Hub cache; existing data is preserved")
    from huggingface_hub import snapshot_download

    snapshot = Path(snapshot_download(EMBEDDING_MODEL, revision=revision, cache_dir=str(hub),
                                     allow_patterns=[*REQUIRED_FILES, *OPTIONAL_FILES]))
    expected = hub / REPOSITORY / "snapshots" / revision
    if snapshot.absolute() != expected.absolute():
        raise ValueError("Downloaded snapshot does not match the selected cache and revision")
    inspect_snapshot(snapshot)
    manifest = {"schema_version": 1, "model": EMBEDDING_MODEL, "revision": revision,
                "sha256": snapshot_hashes(snapshot, hub)}
    with (hub / MANIFEST).open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    _verified_manifest(hub)
    # The existing resolver sees this snapshot only after manifest verification.
    _publish_reference(hub / REPOSITORY / "refs/main", revision)
    return verify(hub)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--revision")
    action.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = verify(args.cache_dir) if args.verify else prepare(args.cache_dir, args.revision)
    print(json.dumps({"model": result["model"], "revision": result["revision"],
                      "verified_files": len(result["sha256"])}))


if __name__ == "__main__":
    main()
