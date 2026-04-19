"""Small JSON file helpers for stable sync output."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def json_text(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def _json_hash_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _snapshot_path(current_path: Path, text: str) -> Path:
    digest = _json_hash_text(text)
    return current_path.parent / "_snapshots" / current_path.stem / f"{digest}.json"


def _write_snapshot(current_path: Path, text: str) -> Path:
    snapshot = _snapshot_path(current_path, text)
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    if not snapshot.exists():
        snapshot.write_text(text)
    return snapshot


def write_json_if_changed(path: Path, data: Any) -> bool:
    """
    Write JSON only when the serialized content changed.

    Returns True when the current file was written, False when it already
    matched. This is for immutable or non-snapshotted outputs.
    """
    text = json_text(data)
    if path.exists() and path.read_text() == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return True


def write_current_json_with_snapshot(path: Path, data: Any) -> tuple[bool, Path]:
    """
    Write the current JSON file and preserve every distinct version.

    The caller keeps using `path` as the current-state convenience file, while
    `_snapshots/<stem>/<sha256>.json` stores content-addressed copies. If an old
    current file exists and differs, it is snapshotted before being replaced so
    upgrading the CLI does not discard the previous version.
    """
    text = json_text(data)
    if path.exists():
        old_text = path.read_text()
        if old_text == text:
            return False, _write_snapshot(path, text)
        _write_snapshot(path, old_text)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    snapshot = _write_snapshot(path, text)
    return True, snapshot
