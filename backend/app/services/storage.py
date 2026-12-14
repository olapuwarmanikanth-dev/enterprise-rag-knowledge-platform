"""Content-addressed, write-once file storage outside any web root.

The storage key is the SHA-256 of the bytes, sharded by its first two characters. Original
filenames are metadata only and never become part of a path, so path traversal through a
filename is impossible. Files are never served raw: the API returns extracted text only.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from app.core.config import get_settings

_KEY = re.compile(r"^[0-9a-f]{64}$")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _path_for(key: str) -> Path:
    if not _KEY.fullmatch(key):
        raise ValueError("invalid storage key")
    root = get_settings().storage_dir
    return root / key[:2] / key


def put(data: bytes) -> str:
    """Store bytes once and return their key. Writing the same bytes again is a no-op."""
    key = sha256_hex(data)
    path = _path_for(key)
    if path.exists():
        return key
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp-{os.getpid()}")
    tmp.write_bytes(data)
    tmp.replace(path)  # atomic on the same filesystem
    return key


def get(key: str) -> bytes:
    return _path_for(key).read_bytes()


def delete(key: str) -> None:
    path = _path_for(key)
    if path.exists():
        path.unlink()


def is_writable() -> bool:
    root = get_settings().storage_dir
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".probe"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError:
        return False
    return True
