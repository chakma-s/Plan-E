"""Unit tests for app/core/security.py and Settings.validate_production_security()."""

import warnings
from datetime import timedelta
import uuid

import jwt
import pytest
from passlib.exc import UnknownHashError

from app.core.config import Settings, settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    get_password_hash,
    verify_password,
)


def test_get_password_hash_generates_salted_bcrypt_hash():
    hash_a = get_password_hash("StrongPass123!")
    hash_b = get_password_hash("StrongPass123!")

    assert hash_a.startswith("$2b$")
    assert len(hash_a) == 60
    assert hash_a != hash_b
    assert hash_a != "StrongPass123!"


def test_verify_password_matches_and_rejects_wrong_password():
    hashed = get_password_hash("CorrectHorse99!")
    assert verify_password("CorrectHorse99!", hashed) is True
    assert verify_password("WrongPassword!", hashed) is False
    assert verify_password("", hashed) is False


def test_verify_password_malformed_hash_raises():
    with pytest.raises(UnknownHashError):
        verify_password("Password123!", "not-a-valid-bcrypt-hash")


def test_create_and_decode_access_token_with_string_and_uuid_subjects():
    token_str = create_access_token("user-abc-123")
    payload_str = decode_access_token(token_str)
    assert payload_str is not None
    assert payload_str["sub"] == "user-abc-123"
    assert "exp" in payload_str
    assert "iat" in payload_str

    uid = uuid.uuid4()
    token_uuid = create_access_token(uid, expires_delta=timedelta(minutes=15))
    payload_uuid = decode_access_token(token_uuid)
    assert payload_uuid is not None
    assert payload_uuid["sub"] == str(uid)
    assert payload_uuid["exp"] - payload_uuid["iat"] == pytest.approx(900, abs=2)


def test_decode_access_token_rejects_expired_token():
    expired_token = create_access_token(
        "expired-user", expires_delta=timedelta(seconds=-5)
    )
    assert decode_access_token(expired_token) is None


def test_decode_access_token_rejects_tampered_malformed_and_wrong_alg():
    valid_token = create_access_token("user-1")
    header, payload, signature = valid_token.split(".")
    flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
    tampered_token = f"{header}.{payload}.{flipped}"

    assert decode_access_token(tampered_token) is None
    assert decode_access_token("not.a.jwt") is None
    assert decode_access_token("") is None

    wrong_secret_token = jwt.encode(
        {"sub": "user-1"}, "completely-different-secret-key-32b", algorithm=settings.ALGORITHM
    )
    assert decode_access_token(wrong_secret_token) is None

    wrong_alg_token = jwt.encode(
        {"sub": "user-1"}, settings.SECRET_KEY, algorithm="HS384"
    )
    assert decode_access_token(wrong_alg_token) is None

    none_alg_token = jwt.encode({"sub": "user-1"}, None, algorithm="none")
    assert decode_access_token(none_alg_token) is None


def test_settings_validate_production_security_fails_fast_on_insecure_prod_key():
    insecure_keys = [
        "super-secret-jwt-key-for-plane-ota-development-change-in-prod",
        "super-secret-dev-key-change-in-production",
        "short-key",
        "",
    ]
    for bad_key in insecure_keys:
        prod_bad = Settings(ENVIRONMENT="production", SECRET_KEY=bad_key)
        with pytest.raises(ValueError, match="CRITICAL SECURITY ERROR"):
            prod_bad.validate_production_security()

    prod_custom = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="a-strong-unique-production-signing-secret-key-2026",
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        prod_custom.validate_production_security()
    assert not any(issubclass(w.category, UserWarning) for w in caught)

    testing_default = Settings(ENVIRONMENT="testing")
    with warnings.catch_warnings(record=True) as caught_test:
        warnings.simplefilter("always")
        testing_default.validate_production_security()
    assert not any(issubclass(w.category, UserWarning) for w in caught_test)
