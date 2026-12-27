"""Versioned, checksummed JSON entries for trusted local build and query caches."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

import retro


def _encode(data, *, canonical=False):
    return json.dumps(data, separators=(",", ":"), sort_keys=canonical,
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def cache_key(namespace, data):
    """An engine update invalidates entries even if the numerical semantics stay fixed."""
    identity = [retro.__version__, retro.SEMANTICS, namespace, data]
    return sha256(_encode(identity, canonical=True)).hexdigest()


def _path(directory, namespace, key):
    if not re.fullmatch("[a-z][a-z0-9_-]*", namespace) or not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("invalid cache namespace or key")
    return Path(directory) / namespace / (key + ".json")


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate cache field")
    return data


def read_entry(cache_dir, namespace, key):
    """Treat absent, stale, incomplete and corrupt entries as misses."""
    path = _path(cache_dir, namespace, key)
    try:
        doc = json.loads(path.read_bytes(), object_pairs_hook=_unique)
        if not isinstance(doc, dict) or doc.keys() != {"key", "payload", "sha256"}:
            return None
        checksum = doc.pop("sha256")
        if doc["key"] != key or not isinstance(doc["payload"], dict):
            return None
        # Preserve declaration order, including in the integrity check.
        return doc["payload"] if checksum == sha256(_encode(doc)).hexdigest() else None
    except (FileNotFoundError, ValueError, RecursionError, OverflowError):
        return None


def write_entry(cache_dir, namespace, key, payload):
    """Publish a complete file in one rename, including when two builders race."""
    path = _path(cache_dir, namespace, key)
    doc = dict(key=key, payload=payload)
    doc["sha256"] = sha256(_encode(doc)).hexdigest()
    data = _encode(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, path)
    finally:
        Path(stream.name).unlink(missing_ok=True)
