"""Virtual API key minting, SHA-256 hashing, constant-time verification, and scope checks."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Sequence


def hash_api_key(raw_key: str) -> str:
    """Return the lowercase SHA-256 hex digest of a raw virtual API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_virtual_key(prefix_tag: str = "live") -> tuple[str, str, str]:
    """Mint a new virtual API key and return `(raw_key, key_prefix, sha256_hex)`."""
    clean_tag = prefix_tag.strip().lower() or "live"
    token = secrets.token_hex(20)
    raw_key = f"ag_{clean_tag}_{token}"
    key_prefix = raw_key[:16]
    return raw_key, key_prefix, hash_api_key(raw_key)


def verify_api_key(raw_key: str, expected_hash: str) -> bool:
    """Verify a raw virtual API key against its stored SHA-256 hash in constant time."""
    if not raw_key or not expected_hash:
        return False
    actual_hash = hash_api_key(raw_key)
    return hmac.compare_digest(actual_hash, expected_hash)


def has_scope(scopes: Sequence[str], required: str) -> bool:
    """Return True if the granted scopes satisfy the required scope."""
    if not required:
        return True
    granted = set(scopes)
    return required in granted or "admin" in granted or "*" in granted
