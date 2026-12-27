import hashlib
import secrets


def generate_api_key(prefix: str = "tmt_live_") -> tuple[str, str, str]:
    """Generate a new API key and return (raw_key, key_prefix, key_hash)."""
    token = secrets.token_urlsafe(24)
    raw_key = f"{prefix}{token}"
    key_prefix = raw_key[:14]
    key_hash = hash_api_key(raw_key)
    return raw_key, key_prefix, key_hash


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
