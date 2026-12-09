"""Tests for password hashing and verification."""

import pytest

from app.core.security import (
    hash_password,
    verify_password,
)


def test_password_is_hashed():
    password = "TestPassword123"
    stored = hash_password(password)

    assert stored != password
    assert password not in stored


def test_correct_password():
    stored = hash_password("TestPassword123")

    assert verify_password("TestPassword123", stored)


def test_wrong_password():
    stored = hash_password("TestPassword123")

    assert not verify_password("WrongPassword", stored)


def test_unique_salts():
    first = hash_password("TestPassword123")
    second = hash_password("TestPassword123")

    assert first != second


def test_short_password():
    with pytest.raises(ValueError):
        hash_password("123")


def test_oauth_account_without_password():
    assert not verify_password("TestPassword123", None)


def test_invalid_stored_hash():
    assert not verify_password(
        "TestPassword123",
        "invalid_hash",
    )


def test_invalid_iteration_count():
    assert not verify_password(
        "TestPassword123",
        "pbkdf2_sha256$999999999$00$00",
    )