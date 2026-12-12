import hashlib
import hmac


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def authenticate(authorization: str | None, key_hashes: dict[str, str]) -> str | None:
    """Return the client name for a valid `Bearer <key>` header, else None."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    presented = hash_key(authorization[7:].strip())
    client = None
    for name, expected in key_hashes.items():
        if hmac.compare_digest(presented, expected.lower()):
            client = name
    return client
