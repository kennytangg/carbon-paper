"""Canonical JSON, SHA-256 and Ed25519 helpers shared by nodes, clients and the auditor."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization

PROTOCOL_VERSION = 1
SIGNED_FIELDS = ("v", "cluster", "party", "kind", "body", "nonce", "client_ts_ms")


def canonical(obj: Any) -> bytes:
    """Deterministic JSON encoding: sorted keys, no whitespace, ASCII only, no NaN."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# Keys ------------------------------------------------------------------------------

def new_private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def private_key_hex(key: Ed25519PrivateKey) -> str:
    return key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption()).hex()


def public_key_hex(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def private_key_from_hex(h: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(h.strip()))


def save_private_key(path: Path, key: Ed25519PrivateKey) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(private_key_hex(key) + "\n", encoding="ascii")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_private_key(path: Path) -> Ed25519PrivateKey:
    return private_key_from_hex(Path(path).read_text(encoding="ascii"))


@lru_cache(maxsize=4096)
def _public_key(pub_hex: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))


# Signed requests -------------------------------------------------------------------

def signing_payload(cluster: str, party: str, kind: str, body: Dict[str, Any], nonce: str,
                    client_ts_ms: int) -> Dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "cluster": cluster, "party": party, "kind": kind, "body": body,
            "nonce": nonce, "client_ts_ms": client_ts_ms}


def sign_request(key: Ed25519PrivateKey, cluster: str, party: str, kind: str, body: Dict[str, Any],
                 nonce: Optional[str] = None, client_ts_ms: Optional[int] = None) -> Dict[str, Any]:
    """Build a request signed over its canonical payload. The nonce makes retries idempotent."""
    payload = signing_payload(cluster, party, kind, body, nonce or secrets.token_hex(16),
                              int(time.time() * 1000) if client_ts_ms is None else int(client_ts_ms))
    return {**payload, "sig": key.sign(canonical(payload)).hex()}


def verify_request(pub_hex: str, request: Dict[str, Any]) -> bool:
    try:
        payload = {k: request[k] for k in SIGNED_FIELDS}
        _public_key(pub_hex).verify(bytes.fromhex(request["sig"]), canonical(payload))
        return True
    except (InvalidSignature, ValueError, KeyError, TypeError):
        return False
