from datetime import datetime, timedelta, timezone

from app.core.security import (
    API_TOKEN_PREFIX,
    generate_api_token,
    hash_api_token,
    is_api_token_expired,
)


def test_generate_and_hash_api_token():
    raw, prefix, digest = generate_api_token()
    assert raw.startswith(API_TOKEN_PREFIX)
    assert len(raw) > 40
    assert prefix.startswith(API_TOKEN_PREFIX)
    assert prefix.endswith("...")
    assert len(digest) == 64
    assert hash_api_token(raw) == digest
    assert hash_api_token(raw + "x") != digest


def test_api_token_expiration_check():
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    assert is_api_token_expired(future) is False
    assert is_api_token_expired(past) is True
    assert is_api_token_expired("not-a-timestamp") is True
