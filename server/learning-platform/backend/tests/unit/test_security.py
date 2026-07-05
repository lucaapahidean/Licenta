"""Unit tests for password hashing and JWT access-token helpers.

These are pure-logic tests: they never touch the database, so they run fast
and in isolation from the rest of the suite.
"""

from datetime import timedelta

import jwt
import pytest

from app.core import security
from app.core.config import settings
from app.core.security import (
    ALGORITHM,
    create_access_token,
    get_password_hash,
    verify_password,
)


def test_password_hash_is_argon2_and_not_plaintext() -> None:
    password = "s3cret-password"
    hashed = get_password_hash(password)
    assert hashed != password
    # The primary hasher is Argon2, so new hashes must carry its identifier.
    assert hashed.startswith("$argon2")


def test_verify_password_round_trip() -> None:
    password = "correct horse battery staple"
    hashed = get_password_hash(password)
    verified, updated_hash = verify_password(password, hashed)
    assert verified is True
    # An up-to-date Argon2 hash never needs to be rewritten.
    assert updated_hash is None


def test_verify_password_rejects_wrong_password() -> None:
    hashed = get_password_hash("the-right-one")
    verified, _updated = verify_password("the-wrong-one", hashed)
    assert verified is False


def test_hashes_are_salted_and_unique() -> None:
    password = "same-input"
    assert get_password_hash(password) != get_password_hash(password)


def test_create_access_token_encodes_subject_and_expiry() -> None:
    subject = "user-42"
    token = create_access_token(subject, expires_delta=timedelta(minutes=30))

    decoded = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    assert decoded["sub"] == subject
    assert "exp" in decoded


def test_access_token_is_signed_with_secret_key() -> None:
    token = create_access_token("user-1", expires_delta=timedelta(minutes=5))
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token, "a-different-secret", algorithms=[ALGORITHM])


def test_expired_access_token_is_rejected() -> None:
    # A token that expired an hour ago must fail verification.
    token = create_access_token("user-1", expires_delta=timedelta(hours=-1))
    with pytest.raises(jwt.ExpiredSignatureError):
        jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])


def test_algorithm_is_hs256() -> None:
    # Guards against an accidental change to a weaker / unexpected algorithm.
    assert security.ALGORITHM == "HS256"
